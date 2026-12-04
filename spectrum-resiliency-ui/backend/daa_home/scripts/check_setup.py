#!/usr/bin/env python3
"""
Phase-1 verification. Run before starting the service for the first time:

  python scripts/check_setup.py                 # everything except Claude
  python scripts/check_setup.py --claude        # also run a 1-turn claude -p with YOUR token
                                                # (prompts for the token; never stored)

Checks: secrets file + permissions, settings, Claude Code binary, the app schema,
every enabled target (connect, read-only enforcement, visible tables), the MCP
server self-test for each target, and the SQL guard.
"""
import getpass
import os
import subprocess
import sys

from _bootstrap import ROOT, db
from daa.config import ConfigError, DEFAULT_CFG_FILE, DEFAULT_SETTINGS_FILE, load_config, set_config
from daa import tools, mcp_server, claude_runner

OK, BAD = "  [ok] ", "  [FAIL] "


def main() -> int:
    failures = 0
    print(f"Code dir:      {ROOT}")
    print(f"Secrets file:  {DEFAULT_CFG_FILE}")
    print(f"Settings file: {DEFAULT_SETTINGS_FILE}")

    print("\n1. Configuration")
    try:
        cfg = load_config()
        set_config(cfg)
        print(OK + f"loaded; targets: {', '.join(cfg.enabled_codes())}")
        print(OK + f"model {cfg.settings.model}, users dir {cfg.users_dir}")
    except ConfigError as exc:
        print(BAD + str(exc))
        return 1

    print("\n2. Claude Code")
    try:
        binary = claude_runner.claude_binary()
        ver = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
        print(OK + f"{binary}: {ver}")
    except Exception as exc:  # noqa: BLE001
        print(BAD + str(exc)); failures += 1

    print("\n3. App schema")
    try:
        db.init_app_pool(cfg)
        with db.app_conn() as c:
            n = db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_users")["n"]
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_targets")
        print(OK + f"reachable as {cfg.app_db.user}; {n} user(s) in daa_users")
        with db.app_conn() as c:
            admins = db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_users WHERE role = 'ADMIN' AND is_active = 'Y'")["n"]
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_documents")
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_files")
        print(OK + f"v3 tables present; {admins} active admin(s)" + ("" if admins else
              "  -> make one: scripts/activate_user.py you@spectrum.com --admin"))
        with db.app_conn() as c:
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_reports")
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_files WHERE report_id IS NULL")
        print(OK + "v4 tables present (daa_reports, daa_files.report_id)")
        with db.app_conn() as c:
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM daa_messages WHERE brief IS NULL")
            db.fetch_one(c, "SELECT COUNT(*) AS n FROM user_constraints WHERE constraint_name = 'CK_DAA_DOCS_STATUS'")
        print(OK + "v5 columns present (daa_messages.brief, extract_status IMAGE)")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"{str(exc).splitlines()[0]}  (did you run sql/001, 004, 005, 006 and 007_engine.sql?)"); failures += 1
    try:
        cfg.uploads_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        probe = cfg.uploads_dir / ".write_test"; probe.write_text("ok"); probe.unlink()
        print(OK + f"uploads dir writable: {cfg.uploads_dir}")
        inside = cfg.data_inside_code_tree()
        if inside:
            print(BAD + "DATA FOLDER INSIDE THE CODE TREE (" + "; ".join(inside) + f"): a code deploy that replaces {cfg.home} deletes it. "
                        "Run  sudo bash scripts/migrate_data.sh  (moves the data to /opt/app/Informatica/scripts/daa_data and prints the path SQL)."); failures += 1
        else:
            print(OK + f"data folders live outside the code tree (uploads {cfg.uploads_dir}, users {cfg.users_dir}); upgrades: sudo bash scripts/deploy.sh <zip>")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"uploads dir {cfg.uploads_dir}: {exc}"); failures += 1

    print("\n4. Targets")
    for t in cfg.targets.values():
        if not t.enabled:
            print(f"  [skip] {t.code}: disabled in cfg"); continue
        try:
            with db.target_conn(t) as c:
                db.fetch_one(c, "SELECT 1 AS ok FROM dual")
            print(OK + f"{t.code}: connected as {t.oracle.user} -> {t.oracle.dsn}")
        except Exception as exc:  # noqa: BLE001
            print(BAD + f"{t.code}: {str(exc).splitlines()[0]}"); failures += 1; continue
        # Write-protection probe: a DML on a real table, WHERE 1=0, under the read-only transaction
        # that target_conn opens. Expected: ORA-01456 (read-only txn) or ORA-01031 (true read-only user).
        try:
            first = tools.list_tables(t, t.default_schema)["tables"]
            probe_table = first[0]["table"] if first else None
        except Exception:  # noqa: BLE001
            probe_table = None
        if probe_table:
            try:
                with db.target_conn(t) as c:
                    with c.cursor() as cur:
                        cur.execute(f'DELETE FROM "{t.default_schema}"."{probe_table}" WHERE 1 = 0')
                print(BAD + f"{t.code}: a DELETE was accepted. Read-only safeguard is NOT in effect."); failures += 1
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if "ORA-01456" in msg or "ORA-01031" in msg:
                    print(OK + f"{t.code}: DML rejected ({'ORA-01456 read-only transaction' if 'ORA-01456' in msg else 'ORA-01031 no privilege'})")
                else:
                    print(BAD + f"{t.code}: DML failed for an unexpected reason: {msg.splitlines()[0][:100]}"); failures += 1
        else:
            print(BAD + f"{t.code}: no visible table in {t.default_schema} to probe"); failures += 1
        for schema in t.allowed_schemas:
            try:
                info = tools.list_tables(t, schema)
                flag = "" if info["count"] else "  <- 0 visible: grants missing?"
                print(OK + f"{t.code}: {schema} has {info['count']} visible tables/views{flag}")
            except Exception as exc:  # noqa: BLE001
                print(BAD + f"{t.code}: list_tables({schema}): {exc}"); failures += 1
        print(f"  --- MCP self-test for {t.code} ---")
        failures += mcp_server.selftest(t)

    print("\n4b. Datasets and catalog")
    try:
        import duckdb, pyarrow  # noqa: F401
        print(OK + f"duckdb {duckdb.__version__}, pyarrow {pyarrow.__version__}")
    except ImportError as exc:
        print(BAD + f"{exc} (pip install -r requirements.txt)"); failures += 1
    from daa import catalog
    for t in cfg.targets.values():
        if not t.enabled:
            continue
        try:
            cat = catalog.build(t)
            print(OK + f"{t.code}: catalog built, {cat['table_count']} tables/views in {cat['build_sec']}s")
        except Exception as exc:  # noqa: BLE001
            print(BAD + f"{t.code}: catalog build failed: {str(exc).splitlines()[0][:160]}"); failures += 1

    print("\n4c. Rendering (reports, PDF, Excel, images)")
    try:
        import jinja2, sqlparse, typst, xlsxwriter  # noqa: F401
        from PIL import Image  # noqa: F401
        print(OK + f"typst {getattr(typst, '__version__', '?')}, xlsxwriter {xlsxwriter.__version__}, jinja2 {jinja2.__version__}, sqlparse {sqlparse.__version__}")
        from daa import filegen
        pdf = filegen.render("pdf", "# Check\n\nTypst works.\n\n| a | b |\n|---|---|\n| 1 | 2 |", "check_setup", None)
        xlsx = filegen.render("xlsx", {"columns": ["a"], "rows": [[1]]}, None, [{"type": "bar", "title": "t", "labels": ["x"], "series": [{"values": [1]}]}])
        print(OK + f"PDF renders ({len(pdf)} bytes), Excel with a native chart renders ({len(xlsx)} bytes)")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"rendering: {str(exc).splitlines()[0][:200]} (pip install -r requirements.txt)"); failures += 1
    try:
        from daa import browser
        st = browser.status()
        if st["available"]:
            print(OK + f"headless Chromium available ({st['path']}): charts and diagrams render pixel-exact in PDF/Excel")
        else:
            print(f"  [warn] headless Chromium not available ({st['reason']}). PDFs/Excel use matplotlib charts and diagrams fall back to code. "
                  "Install with: sudo dnf install -y chromium  (EPEL) and set chromium_path in settings.yaml if it is not /usr/bin/chromium-browser")
    except Exception as exc:  # noqa: BLE001
        print(f"  [warn] chromium probe failed: {str(exc)[:160]}")

    print("\n4d. Engine v5.1 (ETL plan, Informatica spec, styles, orchestrator, detached runs)")
    try:
        from daa import etlplan, informatica, orchestrator, runs, filegen as _fg  # noqa: F401
        import sqlglot  # noqa: F401
        assert _fg.chart_style("dark, no gridlines") == ["dark", "no_gridlines"]
        p = orchestrator.plan({"task_types": ["etl_build"], "documents": [{}], "specificity": "open"}, cfg.settings)
        print(OK + f"etl_build profile: {p['max_turns']} turns, {p['time_budget_sec'] // 60} min (max_turns_cap={cfg.settings.max_turns_cap}, "
                   f"question_timeout_sec={cfg.settings.question_timeout_sec}, idle_timeout_sec={cfg.settings.idle_timeout_sec})")
        from daa import clarify as _cl
        assert _cl.no_questions_requested("don't ask questions") and _cl.normalize([{"question": "Which window?", "options": ["a", "b"]}])["questions"]
        print(OK + f"clarification questions: wait {cfg.settings.clarify_wait_sec}s, up to {cfg.settings.clarify_max_questions} per call; "
                   f"MCP tool timeout {claude_runner._child_env('x', 0)['MCP_TOOL_TIMEOUT']} ms")
        from daa import anomaly as _an
        r = _an.detect_series([(f"d{i}", v) for i, v in enumerate([100, 102, 99, 101, 100, 98, 103, 100, 20, 101, 99, 100])], kind="count")
        extras = []
        try:
            import scipy  # noqa: F401
            extras.append("scipy")
        except Exception:  # noqa: BLE001
            pass
        try:
            import sklearn  # noqa: F401
            extras.append("scikit-learn")
        except Exception:  # noqa: BLE001
            pass
        print(OK + f"anomaly engine: tier {r['tier']}, {len(r['anomalies'])} anomaly in the smoke series; optional voters: {', '.join(extras) or 'none (numpy only)'}; "
                   f"profile time budget {cfg.settings.profile_time_budget_sec}s")
        rd = cfg.users_dir
        print(OK + f"run journals go under {rd}/u<id>/runs/ (users_dir writable: {os.access(str(rd), os.W_OK)})")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"engine v5.1: {str(exc)[:200]}"); failures += 1

    print("\n4e. Presentation v5.4 (Word output, themes, images, custom visuals)")
    try:
        import io as _io
        import docx as _docx
        from daa import filegen as _fg, images as _im
        from daa.render import docx_out as _dx, theme as _th, html_report as _hr
        th = _th.normalize({"accent": "#0076BC", "orientation": "landscape"})
        data = _dx.render_markdown_docx("# Smoke\n\nText **bold**.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n", "Smoke", [], "", "", theme=th)
        d = _docx.Document(_io.BytesIO(data))
        print(OK + f"python-docx {_docx.__version__ if hasattr(_docx, '__version__') else ''}: Word smoke document, {len(d.paragraphs)} paragraphs, {len(d.tables)} table, landscape={d.sections[0].orientation == 1}")
        from PIL import Image as _I
        im = _I.new("RGBA", (300, 100), (0, 0, 0, 0)); 
        from PIL import ImageDraw as _D
        _D.Draw(im).rectangle((10, 10, 290, 90), fill=(0, 118, 188, 255))
        buf = _io.BytesIO(); im.save(buf, "PNG")
        info = _im.info(buf.getvalue(), "png")
        out, ext, notes = _im.transform(buf.getvalue(), [{"op": "recolor", "to": "#1B7F4F"}, {"op": "trim"}], "png")
        svg_smoke = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="#000"/></svg>'
        svg_ok = _im.rasterize_svg(svg_smoke, 64)
        svg_note = "available (Chromium)" if svg_ok else "not available (no Chromium): SVG logos stay vector in PDF/HTML, skipped in Word"
        print(OK + f"images: info kind={info.get('kind')}, monochrome={info.get('monochrome')}; transform -> {ext} ({'; '.join(notes)}); SVG rasterising {svg_note}")
        html = _hr.wrap_authored_html("<div id='v'></div><script>d3.select('#v')</script>", None, libs=["d3", "echarts"]).decode()
        print(OK + f"custom visuals: d3 {'inlined' if 'd3.min.js' not in html and len(html) > 200000 else 'MISSING (static/vendor/d3.min.js)'}, "
                   f"echarts {'inlined' if 'daaChartOption' in html else 'MISSING'}")
        sp = _fg.validate_chart({"type": "heatmap", "title": "t", "data": [["p1", "c1", 1], ["p2", "c1", 2]], "legend": {"bold": True}})
        print(OK + f"chart spec aliases: heatmap from triples -> {len(sp['y_labels'])} rows x {len(sp['labels'])} cols, legend controls kept")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"presentation v5.4: {str(exc)[:200]}"); failures += 1

    print("\n4f. Intent engine v5.5 (generic requests -> deliverables)")
    try:
        from daa import intent as _it, intake as _ik
        probes = {"have a look at edw_dw.fact_sales and tell me if anything is off": "profile", "i need something for my manager on last month's activations": "report",
                  "how do we verify the change worked once it's in prod?": "qa_sql", "write me a query that gives active accounts per market": "sql_write"}
        got = {q: _it.infer(q, q, [], _ik._constraints(q, q), _ik._task_types(q), None, False)["primary"] for q in probes}
        misses = [q for q, exp in probes.items() if got[q] != exp]
        if misses:
            print(BAD + "intent engine misread: " + "; ".join(f"{q[:40]} -> {got[q]}" for q in misses)); failures += 1
        else:
            print(OK + f"intent engine: {len(probes)} generic probes read correctly; {sum(len(v) for v in _it.PARAPHRASES.values())} paraphrase patterns over {len(_it.PARAPHRASES)} intents")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"intent engine: {str(exc)[:200]}"); failures += 1

    print("\n4g. Dashboard generator v5.6")
    try:
        from daa.dashboard import planner as _pl, spec as _sp, frontend as _fe
        from pathlib import Path as _P
        rt = _P(__file__).resolve().parent.parent / "static" / "dashboard-runtime.js"
        sig = _pl.dashboard_signal("build me a dashboard for activations")
        ref = _pl.dashboard_signal("where does the number on the dashboard come from")
        d = _sp.normalize({"title": "smoke", "panels": [{"title": "p", "type": "bar", "dataset": "x", "x": "A", "y": ["B"]}]})
        print(OK + f"planner/spec/frontend import; runtime {rt.stat().st_size // 1024} KB; explicit={sig['explicit']}, reference={not ref['explicit']}; "
                   f"spec defaults: theme {d['theme']['preset']}, mode {d['interactivity']['mode']}, {len(_pl.PURPOSES)} purposes, {len(_pl.THEMES)} themes; "
                   f"screenshots {'available (Chromium)' if _fe.render_png(b'<html><body><script>window.__daaDashboardReady=true</script></body></html>') else 'not available (no Chromium): html only'}")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"dashboard generator: {str(exc)[:200]}"); failures += 1

    print("\n4h. Document Studio + Visual Studio v5.8")
    try:
        from daa.docs import planner as _dp, spec as _ds, handoff as _dh
        from daa.visuals import planner as _vp, spec as _vs, handoff as _vh, frontend as _vf
        from daa.render import theme as _th
        from daa import images as _im
        from pathlib import Path as _P
        tpl = _P(__file__).resolve().parent.parent / "static" / "visual-templates.js"
        th = _th.normalize({"watermark": "DRAFT", "header_image": {"source": "doc:1", "position": "left"}, "palette_from": ["doc:1"]})
        wm = _im.text_watermark_png("DRAFT", "#0076BC", 0.1)
        caps = _th.capabilities("md", th)
        sig = _dp.document_signal("write a runbook for the nightly load")
        vsig = _vp._detect_type("a waterfall of the revenue bridge")
        man = {"template": "waterfall", "lib": "d3", "shape": "category_value", "data": [{"category": "Start", "group": "", "value": 100}, {"category": "Delta", "group": "", "value": -20}], "options": {},
               "theme": {"accent": "#0076BC", "colors": ["#0076BC"], "dark": False, "style": []}, "title": "smoke", "size": {"height": 300}}
        html = _vf.render_scripted(man)
        qa = _vh.qa_render(html, 300)
        print(OK + f"document planner: {len(_dp.KINDS)} kinds, signal runbook={sig['kind'] == 'runbook'}; theme assets normalised (watermark text, header image, palette_from), "
                   f"text watermark {len(wm)} bytes, md capability notes {len(caps)}; document ops {len(_ds.OPS)}")
        print(OK + f"visual planner: {len(_vp.TEMPLATES)} D3 templates in {tpl.name} ({tpl.stat().st_size // 1024} KB), {len(_vp.NATIVE)} native types; route for 'waterfall' = {vsig.get('route')}/{vsig.get('template')}; "
                   f"visual ops {len(_vs.OPS)}; Chromium QA {'ok: drawn' if qa.get('ok') else ('not available (no Chromium): QA skipped at runtime' if not qa.get('checked') else 'FAILED: ' + '; '.join(qa.get('errors') or []))}")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"document/visual studio v5.8: {str(exc)[:200]}"); failures += 1

    print("\n4i. Dashboard engine v5.9 (feedback interpreter, renderers)")
    try:
        from daa.dashboard import planner as _pl, spec as _sp, frontend as _fe
        from pathlib import Path as _P
        rt = _P(__file__).resolve().parent.parent / "static" / "dashboard-runtime.js"
        js = rt.read_text(encoding="utf-8")
        dash = {"panels": [{"id": "p1", "title": "Activations by region", "type": "bar", "dataset": "a", "x": "REGION", "y": ["ACTIVATIONS"]}], "kpis": [], "interactivity": {"filters": []}}
        r = _pl.interpret_feedback("make it dark, add a target line at 500 on the region chart, two per row, undo", dash, ["REGION", "ACTIVATIONS"])
        feats = all(k in js for k in ("decorate(", "renderCrumb", "saveHash", "previous period", "tr.totals", "kpi-flag"))
        print(OK + f"{len(_sp.OPS)} ops, {len(_sp.PRESETS)} presets; interpreter mapped {len(r['ops'])} of 4 clauses ({', '.join(o['op'] for o in r['ops'])}); "
                   f"runtime {rt.stat().st_size // 1024} KB with annotations/drill/compare/hash/heat/thresholds = {feats}; xlsx export {'ok' if callable(getattr(_fe, 'render_xlsx', None)) else 'missing'}")
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"dashboard engine v5.9: {str(exc)[:200]}"); failures += 1

    print("\n4j. Request engines v6.0 (inference, planning, communication, curation)")
    try:
        from daa.request import inference as _inf, planning as _plan, curation as _cur, ledger as _led
        from daa import intake as _intake, intent as _intent
        from daa.docs import planner as _dpl
        q = "Give me the QA check SQLs, load logic SQLs for the SALES_A extract and a dashboard for the other extract. Also make the title of the PDF from earlier bold."
        led = {"items": [{"kind": "upload", "id": 3, "title": "SALES_A_extract.xlsx", "tokens": _led.tokens("SALES_A_extract.xlsx"), "when": "1", "doc_kind": "spreadsheet", "tables": [], "order": 1},
                         {"kind": "upload", "id": 4, "title": "RETURNS_B_extract.xlsx", "tokens": _led.tokens("RETURNS_B_extract.xlsx"), "when": "2", "doc_kind": "spreadsheet", "tables": [], "order": 0},
                         {"kind": "document", "id": 7, "title": "Q3 review", "tokens": _led.tokens("Q3 review"), "when": "3", "formats": ["pdf"], "version": 2, "order": 0}], "turns": [{"message_id": 1}]}
        docs = [{"doc_id": 3, "file_name": "SALES_A_extract.xlsx"}, {"doc_id": 4, "file_name": "RETURNS_B_extract.xlsx"}]
        low = q.lower(); cons = _intake._constraints(q, low); tt = _intake._task_types(low)
        u = _intent.infer(q, low, docs, cons, tt, None, True)
        r = _inf.infer(q, u, cons, tt, docs, led, None)
        w = _plan.plan(r, u, cons, docs)
        fb = _dpl.interpret_feedback("rename the Findings section to 'Key results' and also as word", {"version": 1, "formats": ["pdf"], "sections": [{"id": "s1", "title": "Findings"}]})
        kinds = [a["kind"] for a in r["asks"]]
        ok_ = kinds == ["qa_sql", "etl_build", "dashboard", "report"] and r["asks"][3].get("edit") and w["order"][0] == ["edit:4"] and len(fb["ops"]) == 2
        print((OK if ok_ else BAD) + f"asks {kinds}; subjects {[ [x['doc_id'] for x in a['subjects']['uploads']] for a in r['asks']]}; edit -> {r['asks'][3]['edit']['resolved']['describe'] if r['asks'][3].get('edit') else None}; "
              f"order {w['order']}; curate tool {'present' if callable(getattr(_cur, 'audit', None)) else 'missing'}; document feedback mapped {len(fb['ops'])} ops")
        if not ok_:
            failures += 1
    except Exception as exc:  # noqa: BLE001
        print(BAD + f"request engines v6.0: {str(exc)[:200]}"); failures += 1

    print("\n5. SQL guard")
    from daa.sql_guard import GuardError, validate
    try:
        validate("SELECT 1 FROM dual", ["SYS"], "SYS", 10)
        try:
            validate("DELETE FROM x.y", ["X"], "X", 10); print(BAD + "guard accepted DELETE"); failures += 1
        except GuardError:
            print(OK + "guard rejects DELETE")
    except Exception as exc:  # noqa: BLE001
        print(BAD + str(exc)); failures += 1

    if "--claude" in sys.argv:
        print("\n6. Claude seat test (your token, used once, not stored)")
        token = getpass.getpass("Paste a token from `claude setup-token`: ").strip()
        res = claude_runner.validate_token_live(0, token)
        print((OK if res["ok"] else BAD) + res["detail"][:300])
        failures += 0 if res["ok"] else 1
        try:
            os.rmdir(os.path.join(str(cfg.users_dir), "u0", "work")); os.rmdir(os.path.join(str(cfg.users_dir), "u0"))
        except OSError:
            pass

    db.close_pools()
    print("\nRESULT:", "all checks passed" if failures == 0 else f"{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
