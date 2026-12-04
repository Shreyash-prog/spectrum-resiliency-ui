"""
A report the agent writes: Markdown in, a downloadable PDF / HTML / XLSX / PPTX out, through the same report kit and the
same per-owner report store as the executive report (Quality > Reports lists it; housekeeping retires it).

Markdown understood (what Claude writes): `# title`, `## section`, paragraphs, `- bullets`, pipe tables, ```code```,
`**bold**` (kept as plain text), `[label](url)` -> "label (url)". Nothing is executed; it is text.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..platform import store
from ..resiliency import warehouse as wh
from ..services import report_kit

FORMATS = ("pdf", "html", "xlsx", "pptx")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_MARK = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`")


def _plain(s: str) -> str:
    s = _LINK.sub(lambda m: f"{m.group(1)} ({m.group(2)})", s)
    return _MARK.sub(lambda m: m.group(1) or m.group(2) or m.group(3) or "", s).strip()


def _cells(line: str) -> List[str]:
    return [_plain(c) for c in line.strip().strip("|").split("|")]


def model(title: str, markdown: str, env: str, actor: str) -> Dict[str, Any]:
    sections: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {"title": "Summary", "intro": "", "blocks": []}
    para: List[str] = []
    bullets: List[str] = []
    table: List[str] = []
    code: List[str] = []
    in_code = False
    doc_title = title.strip()

    def flush_para():
        nonlocal para
        if para:
            cur["blocks"].append({"type": "text", "text": _plain(" ".join(para))}); para = []

    def flush_bullets():
        nonlocal bullets
        if bullets:
            cur["blocks"].append({"type": "bullets", "items": bullets}); bullets = []

    def flush_table():
        nonlocal table
        rows = [ln for ln in table if not re.fullmatch(r"\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*", ln)]
        if rows:
            cols = _cells(rows[0])
            body = [(_cells(r) + [""] * len(cols))[: len(cols)] for r in rows[1:]]
            cur["blocks"].append({"type": "table", "columns": cols, "rows": body, "sheet": (cur["title"] or "Table")[:28], "tone_col": None})
        table = []

    def flush_all():
        flush_para(); flush_bullets(); flush_table()

    def new_section(t: str):
        nonlocal cur
        flush_all()
        if cur["blocks"] or cur["intro"]:
            sections.append(cur)
        cur = {"title": _plain(t)[:120] or "Section", "intro": "", "blocks": []}

    for raw in (markdown or "").splitlines():
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                cur["blocks"].append({"type": "code", "text": "\n".join(code)}); code = []
            else:
                flush_all()
            in_code = not in_code
            continue
        if in_code:
            code.append(raw); continue
        if line.strip().startswith("|") and line.count("|") >= 2:
            flush_para(); flush_bullets(); table.append(line); continue
        if table:
            flush_table()
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            if len(m.group(1)) == 1 and not sections and not cur["blocks"]:
                doc_title = _plain(m.group(2)) or doc_title
            else:
                new_section(m.group(2))
            continue
        mb = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$", line)
        if mb:
            flush_para(); bullets.append(_plain(mb.group(1))); continue
        if not line.strip():
            flush_para(); flush_bullets(); continue
        flush_bullets(); para.append(line.strip())
    if in_code and code:
        cur["blocks"].append({"type": "code", "text": "\n".join(code)})
    flush_all()
    if cur["blocks"] or cur["intro"] or not sections:
        sections.append(cur)
    clock = wh.now().astimezone(wh.OPS_TZ)
    return {"title": doc_title[:160] or "Report", "subtitle": f"{env} - {clock:%A %d %B %Y, %H:%M %Z} - written by the Analyst (Claude) for {actor}",
            "kind": "agent", "banner": {"text": "Analyst report - read-only evidence; figures cite the query ids in the answer", "tone": "ok"},
            "kpis": [], "sections": sections}


def chart_png(spec: Dict[str, Any], fmt: str = "png") -> bytes:
    """A chart spec (kind, title, x, series[{name, data, line?}], stacked?, band?, matrix?) as PNG (PDF / PPTX / XLSX) or SVG (HTML)."""
    import io
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker as mticker
    kind = str(spec.get("kind") or "line")
    xs = [str(v) for v in (spec.get("x") or [])]
    series = (spec.get("series") or [])[:8]
    palette = ["#2F7DF6", "#E0524D", "#E0A030", "#7C6BD6", "#2FA37A", "#18A0C4", "#C2418B", "#7B8794"]
    fig, ax = plt.subplots(figsize=(8.2, 3.2 if kind not in ("pie", "doughnut", "horizontal_bar") else 3.6), dpi=150)
    nan = float("nan")

    def ys(ser):
        d = [None if v is None else float(v) for v in (ser.get("data") or [])][: len(xs)]
        return [nan if v is None else v for v in d] + [nan] * (len(xs) - len(d))
    fmt_k = mticker.FuncFormatter(lambda v, _: f"{v:,.0f}")
    if kind == "heatmap":
        m = [[nan if v is None else float(v) for v in row] for row in (spec.get("matrix") or [])]
        im = ax.imshow(m, aspect="auto", cmap="Blues")
        ax.set_xticks(range(len(xs))); ax.set_xticklabels(xs, rotation=45, ha="right", fontsize=7)
        ax.set_yticks(range(len(spec.get("y_labels") or []))); ax.set_yticklabels(spec.get("y_labels") or [], fontsize=7)
        fig.colorbar(im, ax=ax, fraction=0.03)
    elif kind in ("pie", "doughnut"):
        vals = ys(series[0]) if series else []
        keep = [(x, v) for x, v in zip(xs, vals) if v == v and v > 0]
        ax.pie([v for _, v in keep], labels=[x[:16] for x, _ in keep], autopct="%1.0f%%", startangle=90, colors=palette, wedgeprops={"width": 0.45} if kind == "doughnut" else None, textprops={"fontsize": 7})
        ax.axis("equal")
    elif kind == "scatter":
        px = []
        for v in xs:
            try:
                px.append(float(v))
            except ValueError:
                px.append(nan)
        ax.scatter(px, ys(series[0]) if series else [], s=14, color=palette[0])
        ax.xaxis.set_major_formatter(fmt_k)
    elif kind == "horizontal_bar":
        n = max(1, len(series)); h = 0.8 / n
        for i, ser in enumerate(series):
            ax.barh([k + (i - (n - 1) / 2) * h for k in range(len(xs))], ys(ser), height=h, color=palette[i % 8], label=str(ser.get("name") or "value"))
        ax.set_yticks(range(len(xs))); ax.set_yticklabels([x[:22] for x in xs], fontsize=7); ax.invert_yaxis()
        ax.xaxis.set_major_formatter(fmt_k)
    else:
        stack = bool(spec.get("stacked")) or kind == "stacked_bar"
        band = spec.get("band") or {}
        if band.get("lower") is not None and band.get("upper") is not None and xs:
            ax.fill_between(range(len(xs)), [float(band["lower"])] * len(xs), [float(band["upper"])] * len(xs), color="#2F7DF6", alpha=0.08, label="expected band")
        bars = [s_ for s_ in series if kind in ("bar", "stacked_bar", "mixed") and not (kind == "mixed" and s_.get("line"))]
        n = max(1, len(bars)); w = 0.8 / (1 if stack else n)
        bottom = [0.0] * len(xs)
        bi = 0
        for i, ser in enumerate(series):
            y = ys(ser)
            if ser in bars:
                if stack:
                    ax.bar(range(len(xs)), [0 if v != v else v for v in y], width=0.8, bottom=bottom, color=palette[i % 8], label=str(ser.get("name") or "value"))
                    bottom = [b + (0 if v != v else v) for b, v in zip(bottom, y)]
                else:
                    ax.bar([k + (bi - (n - 1) / 2) * w for k in range(len(xs))], y, width=w, color=palette[i % 8], label=str(ser.get("name") or "value")); bi += 1
            elif kind == "area":
                ax.fill_between(range(len(xs)), [0 if v != v else v for v in y], color=palette[i % 8], alpha=0.18)
                ax.plot(range(len(xs)), y, lw=1.8, color=palette[i % 8], label=str(ser.get("name") or "value"))
            else:
                ax.plot(range(len(xs)), y, marker="o", ms=3, lw=1.6, color=palette[i % 8], label=str(ser.get("name") or "value"))
        ax.set_xticks(range(len(xs)))
        step = max(1, len(xs) // 12)
        ax.set_xticklabels([x[:14] if k % step == 0 else "" for k, x in enumerate(xs)], rotation=45, ha="right", fontsize=7)
        ax.yaxis.set_major_formatter(fmt_k)
        ax.grid(axis="y", color="#E5E7EB", lw=0.6)
        if len(series) > 1 or band:
            ax.legend(fontsize=7, frameon=False)
    if spec.get("unit") and kind not in ("pie", "doughnut", "heatmap"):
        ax.set_ylabel(str(spec["unit"]), fontsize=8)
    ax.tick_params(labelsize=8)
    ax.set_title(str(spec.get("title") or ""), fontsize=10, loc="left")
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt)
    plt.close(fig)
    return buf.getvalue()


def build(actor: str, env: str, title: str, markdown: str, fmt: str = "pdf", charts: Optional[List[Dict[str, Any]]] = None,
          chart_problems: Optional[List[str]] = None) -> Dict[str, Any]:
    fmt = (fmt or "pdf").lower().strip()
    if fmt not in FORMATS:
        raise ValueError(f"Format must be one of {', '.join(FORMATS)}")
    if not (markdown or "").strip():
        raise ValueError("The report body is empty")
    from ..security import files as _sec_files                      # no credential reaches a report (app/security/files.py)
    title, markdown = _sec_files.scrub_content(title or "Report", "report", actor), _sec_files.scrub_content(markdown, "report", actor)
    charts = _sec_files.scrub_content(charts, "report", actor)
    m = model(title or "Report", markdown[:400_000], env, actor)
    figs = []
    problems: List[str] = list(chart_problems or [])                 # charts that were asked for and are NOT in the file, in words the model can act on
    asked = len(charts or []) + len(problems)
    for i, spec in enumerate((charts or [])[:8]):
        label = str((spec or {}).get("title") or (spec or {}).get("kind") or "untitled")[:80] if isinstance(spec, dict) else "not an object"
        if isinstance(spec, dict) and spec.get("x") and (spec.get("series") or spec.get("matrix")):
            try:
                figs.append({"type": "image", "png": chart_png(spec, "png"), "svg": chart_png(spec, "svg"), "caption": str(spec.get("title") or "")[:160]})
            except Exception as exc:  # noqa: BLE001 - a bad spec never blocks the report; the result says it is missing
                problems.append(f"Chart {i + 1} ({label}) was NOT drawn: {type(exc).__name__}: {str(exc)[:120]}")
        else:
            problems.append(f"Chart {i + 1} ({label}) was NOT drawn: a chart needs `x` (labels) and `series` [{{name, data}}] with the numbers inline")
    if len(charts or []) > 8:
        problems.append(f"Only the first 8 of {len(charts or [])} charts are drawn in a report")
    if figs:
        m["sections"].insert(1 if len(m["sections"]) > 1 else 0, {"title": "Charts", "intro": "", "blocks": figs})
    data = _sec_files.scrub_bytes(fmt, report_kit.build(m, fmt), "report", actor)
    rid = "RPT-" + store.new_id("x")[2:]
    out = store.data_dir() / "reports" / actor.replace("@", "_at_")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{rid}.{fmt}"
    path.write_bytes(data)
    name = re.sub(r"[\x00-\x1f/\\]+", " ", m["title"]).strip()[:160] or "Report"
    store.exec_("INSERT INTO so_reports (report_id, owner, title, kind, path, created_at, meta) VALUES (?,?,?,?,?,?,?)",
                (rid, actor, name, fmt, str(path), wh.now().timestamp(), store.jdump({"env": env, "source": "Analyst (Claude)", "sections": len(m["sections"])})))
    store.audit("report", "GENERATED", actor=actor, env=env, object_type="report", object_id=rid, detail={"format": fmt, "bytes": len(data), "by": "claude"})
    res = {"report_id": rid, "title": name, "format": fmt, "bytes": len(data), "url": f"/api/v1/copilot/files/{rid}", "sections": len(m["sections"]), "charts": len(figs)}
    try:                                                              # what the stored file REALLY holds, read back from disk (never from the request)
        from ..copilot import file_manifest
        man = file_manifest.for_bytes(fmt, path.read_bytes(), asked, problems)
        res["manifest"], res["written"] = man, file_manifest.summary(man)
        res["charts"] = int(man.get("charts_written") or 0)
        if man.get("warnings"):
            res["warnings"] = man["warnings"]
    except Exception:  # noqa: BLE001 - the file exists; only its description is missing
        pass
    return res
