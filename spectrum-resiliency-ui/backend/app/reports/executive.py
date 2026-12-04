"""
Executive resiliency report. Builds ONE report model from the live evaluation (status engine, incidents,
recovery timeline, query provenance) and renders it with the Studio's existing report kit
(app.services.report_kit: PDF / XLSX / HTML / PPTX from the same model) - no new rendering stack.
"""
from __future__ import annotations

import datetime as dt
import io
from typing import Any, Dict, List

from ..platform import store
from ..resiliency import engine, incidents as inc_mod, warehouse as wh
from ..services import report_kit

TONE = {"critical": "bad", "warning": "warn", "healthy": "ok", "info": "info"}


def _volume_png(evals: List[Dict[str, Any]]) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [e for e in evals if e.get("rows") is not None and (e.get("baseline") or {}).get("expected")]
    fig, ax = plt.subplots(figsize=(8.2, 3.0), dpi=150)
    names = [e["name"] for e in rows]
    pct = [100.0 * e["rows"] / e["baseline"]["expected"] for e in rows]
    colors = ["#DC2626" if p < 50 else "#D97706" if p < 85 or p > 125 else "#0B66C3" for p in pct]
    ax.barh(names, pct, color=colors)
    ax.axvline(100, color="#0B1F3A", lw=1, ls="--")
    ax.set_xlabel("Rows loaded today as % of expected (same-weekday baseline)")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(labelsize=8)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def model(env: str) -> Dict[str, Any]:
    incs = inc_mod.list_incidents(env)
    evals = []
    for p in wh.products():
        e = engine.evaluate(p, incidents=incs)
        e["name"], e["tier"], e["owner"] = p["name"], p.get("tier"), p.get("owner")
        evals.append(e)
    crit = [e for e in evals if e["severity"] == "critical"]
    due = [e for e in evals if e["status"] not in ("NO DATA", "SUPPRESSED", "NOT STARTED", "IN PROGRESS")]
    met = [e for e in due if e["status"] in ("COMPLETED", "RECOVERED") and e.get("slo_met") is not False]
    open_i = [i for i in incs if i["state"] != "CLOSED"]
    resolved = [i for i in incs if i["state"] in ("VERIFIED", "CLOSED")]
    clock = wh.now().astimezone(wh.OPS_TZ)
    demo = " - DEMO (synthetic data)" if wh.is_demo() else ""
    sections = [
        {"title": "Portfolio status", "intro": "Each data product judged against its agreed contract (calendar, time zone, window, deadline + grace). "
                                               "NOT STARTED / IN PROGRESS / NO DATA / SUPPRESSED are reported but are not failures.",
         "blocks": [{"type": "table", "sheet": "Products", "columns": ["Product", "Tier", "Status", "Rows", "Expected", "SLO met", "Why"], "tone_col": 2,
                     "rows": [[e["name"], e["tier"], e["status"], e.get("rows") if e.get("rows") is not None else "-",
                               round((e.get("baseline") or {}).get("expected") or 0), {True: "yes", False: "no", None: "-"}[e.get("slo_met")],
                               "; ".join(e["reasons"])[:160]] for e in evals]},
                    {"type": "image", "png": _volume_png(evals), "caption": "Today's volume vs the expected baseline (dashed line = 100%)"}]},
        {"title": "Incidents", "intro": f"{len(open_i)} open, {len(resolved)} resolved/closed in {env}.",
         "blocks": [{"type": "table", "sheet": "Incidents", "columns": ["Incident", "Severity", "Product", "State", "Owner", "Age (min)", "Downstream impact"], "tone_col": 3,
                     "rows": [[i["incident_id"], i["severity"], i["product_name"], i["state"], i.get("owner") or "-", i["age_min"],
                               ", ".join(d["name"] for d in (i.get("impact") or {}).get("downstream_products", [])) or "-"] for i in incs]}]},
    ]
    for i in resolved[:3] + open_i[:3]:
        full = inc_mod.get(i["incident_id"])
        sections.append({"title": f"{i['incident_id']} - {i['title']}", "intro": f"State {i['state']}; detected {dt.datetime.fromtimestamp(i['detected_at'], wh.OPS_TZ):%d %b %H:%M %Z}.",
                         "blocks": [{"type": "bullets", "items": [f"{dt.datetime.fromtimestamp(ev['at'], wh.OPS_TZ):%H:%M} {ev['kind']}{' -> ' + ev['to_state'] if ev.get('to_state') else ''}: {ev.get('note') or ''}"
                                                                  for ev in full["events"]][-12:]}]
                         + ([{"type": "table", "sheet": f"{i['incident_id'][-6:]} actions", "columns": ["Action", "Status", "Proposed by", "Approved by"],
                              "rows": [[a["title"], a["status"], a.get("proposed_by"), a.get("approved_by") or "-"] for a in full["actions"]]}] if full["actions"] else [])})
    qlog = store.rows("SELECT query_id, purpose, row_count, elapsed_ms, status FROM so_query_log WHERE env = ? ORDER BY at DESC LIMIT 25", (env,))
    sections.append({"title": "Evidence provenance", "intro": "Queries behind the figures (guarded, read-only). Source: " + wh.executor_for(env).label,
                     "blocks": [{"type": "table", "sheet": "Queries", "columns": ["Query", "Purpose", "Rows", "ms", "Status"],
                                 "rows": [[q["query_id"], q["purpose"], q["row_count"], q["elapsed_ms"], q["status"]] for q in qlog]}]})
    slo_pct = round(100 * len(met) / len(due), 1) if due else None
    return {"title": f"Data Resiliency Executive Report{demo}", "subtitle": f"{env} - {clock:%A %d %B %Y, %H:%M %Z}", "kind": "executive",
            "banner": {"text": (f"{len(crit)} product(s) need attention" if crit else "All due data products are healthy") + demo,
                       "tone": "bad" if crit else "ok"},
            "kpis": [("Products", len(evals), "0B1F3A"), ("SLO adherence", f"{slo_pct}%" if slo_pct is not None else "-", "0B66C3"),
                     ("Critical", len(crit), "DC2626"), ("Open incidents", len(open_i), "D97706"), ("Recovered", len(resolved), "059669")],
            "sections": sections, "_meta": {"products": len(evals), "open_incidents": len(open_i)}}


def build(env: str, actor: str, fmt: str = "pdf") -> Dict[str, Any]:
    m = model(env)
    meta = m.pop("_meta")
    data = report_kit.build(m, fmt)
    rid = "RPT-" + store.new_id("x")[2:]
    out = store.data_dir() / "reports" / actor.replace("@", "_at_")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{rid}.{fmt}"
    path.write_bytes(data)
    title = f"Resiliency report {wh.now().astimezone(wh.OPS_TZ):%Y-%m-%d %H%M}"
    store.exec_("INSERT INTO so_reports (report_id, owner, title, kind, path, created_at, meta) VALUES (?,?,?,?,?,?,?)",
                (rid, actor, title, fmt, str(path), wh.now().timestamp(), store.jdump({"env": env, **meta})))
    store.audit("report", "GENERATED", actor=actor, env=env, object_type="report", object_id=rid, detail={"format": fmt, "bytes": len(data)})
    return {"report_id": rid, "title": title, "format": fmt, "bytes": len(data), "url": f"/api/v1/copilot/files/{rid}", **meta}
