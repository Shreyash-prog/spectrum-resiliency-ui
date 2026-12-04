"""Data compare report (compare-v1): comparison or single-side profile.

HTML is a self-contained, interactive page (animated bars and curves, hover numbers,
click a column to filter the table, search, chips, sorting, light and dark themes; data
embedded as JSON, no network needed, the script is compare_report.js); PDF / Excel /
PowerPoint go through report_kit with matplotlib charts.
"""
from __future__ import annotations

import html
import io
import json
import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import report_kit

ENV_COLOR = {"DEV": ("#E0F2FE", "#0369A1"), "QA": ("#FEF3C7", "#B45309"), "UAT": ("#EDE9FE", "#6D28D9"), "PROD": ("#DCFCE7", "#15803D"), "NONPROD": ("#FEF3C7", "#B45309")}
METRICS = [("null_pct", "Null %"), ("neg_pct", "Negative %"), ("zero_pct", "Zero %")]


def _e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""))


def _fmt_pct(v: Optional[float]) -> str:
    if v is None:
        return "-"
    return "0%" if v == 0 else (f"{v:.2f}".rstrip("0").rstrip(".") + "%")


def _side_title(s: Dict[str, Any]) -> str:
    return f"{s['schema']}.{s['table']}"


def _filters_text(s: Dict[str, Any]) -> str:
    fs = [f"{f['column']} {f.get('from') or '…'} to {f.get('to') or '…'}" for f in s.get("filters") or [] if f.get("column")]
    return " · ".join(fs) if fs else "no date filter"


SIDE_COLOR = ["#0B66C3", "#0E7490", "#B45309", "#15803D"]
_JS_PATH = None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f or f in (float("inf"), float("-inf")) else round(f, 4)


def _json_for_script(obj: Any) -> str:
    """JSON that is safe inside <script type=application/json>: no '</script', no '<!--', no U+2028/2029."""
    s = json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _payload(res: Dict[str, Any]) -> Dict[str, Any]:
    sides = res["sides"]
    cmp_ = res.get("compare")
    by_side = [{c["name"]: c for c in s.get("columns") or []} for s in sides]
    if cmp_:
        base = [{"n": r["name"], "k": r.get("kind") or "", "st": r["status"], "mx": _num(r.get("max_diff_pp")), "w": bool(r.get("within")),
                 "d": {k: _num(v) for k, v in (r.get("diffs") or {}).items()}} for r in cmp_["rows"]]
    else:
        names: List[str] = []
        for s in sides:
            for c in s.get("columns") or []:
                if c["name"] not in names:
                    names.append(c["name"])
        base = [{"n": n, "k": next((b[n].get("kind") for b in by_side if n in b), "") or "", "st": "profile", "mx": None, "w": False, "d": {}} for n in names]
    for r in base:
        r["c"] = [({"t": int(by_side[i][r["n"]].get("total_rows") or 0), **{k: _num(by_side[i][r["n"]].get(k)) for k, _ in METRICS}} if r["n"] in by_side[i] else None) for i in range(len(sides))]
    return {"mode": "compare" if cmp_ else "profile", "threshold": _num(cmp_["threshold"]) if cmp_ else None, "metrics": [list(m) for m in METRICS],
            "sides": [{"label": str(s["label"]), "env": str(s.get("env") or ""), "table": _side_title(s), "filters": _filters_text(s), "total": int(s.get("total_rows") or 0),
                       "ncols": len(s.get("columns") or []), "vol": [[str(v["day"]), int(v["rows"])] for v in (s.get("volume") or []) if v.get("day") is not None and _num(v.get("rows")) is not None]}
                      for s in sides], "rows": base}


def _report_js() -> str:
    from pathlib import Path
    return (Path(__file__).with_name("compare_report.js")).read_text(encoding="utf-8")


_CSS = """
:root{--bg:#F4F7FB;--panel:#fff;--ink:#0F172A;--muted:#475569;--faint:#5B6B82;--line:#E2E8F0;--soft:#F8FAFC;--accent:#0B66C3;--s0:#0B66C3;--s1:#0E7490;--s2:#B45309;--s3:#15803D;
--flag:#B42318;--flagtint:rgba(220,38,38,.09);--hot:#E8F1FB;--seltint:#DBEAFE;--hotbg:#FEE2E2;--ok:#047857;--hatch-bg:#FEF2F2;--hatch-fg:#FCA5A5;--tipbg:#0F2A4D;--tipfg:#fff;--shadow:0 1px 2px #0F172A14;--chip:#fff}
[data-theme=dark]{--bg:#0A1A30;--panel:#10264A;--ink:#E6EEF9;--muted:#B3C2DB;--faint:#9DB0CE;--line:#27456F;--soft:#0D2142;--accent:#7DB8FF;--s0:#60A5FA;--s1:#22D3EE;--s2:#FBBF24;--s3:#4ADE80;
--flag:#FCA5A5;--flagtint:rgba(251,191,36,.16);--hot:#173566;--seltint:#1E4380;--hotbg:#4A3A1E;--ok:#6EE7B7;--hatch-bg:#2D2A1E;--hatch-fg:#8A6D2E;--tipbg:#EAF2FF;--tipfg:#0F172A;--shadow:none;--chip:#10264A}
*{box-sizing:border-box}html{color-scheme:light dark}body{margin:0;font:14px/1.5 'Segoe UI',Inter,system-ui,sans-serif;color:var(--ink);background:var(--bg)}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}.sr{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
.wrap{max-width:1280px;margin:0 auto;padding:0 28px 40px}header{background:radial-gradient(120% 160% at 0% 0%,#0B66C3 0%,#0B2A4A 40%,#06142A 100%);color:#fff;border-top:4px solid #22D3EE;padding:26px 0 22px}
.hrow{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}.brand{display:flex;gap:16px;align-items:center}.logo{width:58px;height:58px;border-radius:16px;background:linear-gradient(135deg,#0EA5E9,#1E3A8A);display:grid;place-items:center;font-weight:900;font-size:28px;box-shadow:0 0 0 2px #22D3EE55,0 10px 30px #0EA5E955}
.eyebrow{color:#67E8F9;font-weight:700;font-size:12px;letter-spacing:.02em}h1{margin:2px 0;font-size:30px;letter-spacing:-.01em;overflow-wrap:anywhere}.hsub{color:#BAE6FD;font-size:13px}
.tbtn{background:rgba(255,255,255,.12);color:#fff;border:1px solid rgba(255,255,255,.35);border-radius:999px;padding:7px 14px;font-weight:700;cursor:pointer;white-space:nowrap}.tbtn:hover{background:rgba(255,255,255,.22)}
.wave{margin:16px 0 12px;height:34px;background:#0A2342;border-radius:10px;overflow:hidden;position:relative}.wave svg{position:absolute;inset:0;width:200%;height:100%;animation:drift 18s linear infinite}
@keyframes drift{to{transform:translateX(-50%)}}@media (prefers-reduced-motion:reduce){.wave svg{animation:none}}
.summary{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14);border-radius:12px;padding:12px 14px;font-size:13.5px}
h2{font-size:20px;margin:28px 0 2px}.lead{color:var(--muted);font-size:13px;margin:0 0 12px}.xcards{display:flex;gap:16px;flex-wrap:wrap}
.warn{display:flex;gap:10px;align-items:flex-start;background:var(--flagtint);border:1px solid var(--flag);border-left:6px solid var(--flag);border-radius:12px;padding:12px 14px;margin:16px 0 0;color:var(--ink)}.warn b{color:var(--flag)}.warn .sub{display:block}
.xcard{background:var(--panel);border:1px solid var(--line);border-top:4px solid;border-radius:14px;padding:14px 16px;min-width:250px;box-shadow:var(--shadow)}
.xtop{display:flex;justify-content:space-between;gap:8px}.env{font-size:11px;font-weight:800;border-radius:6px;padding:2px 8px}.ref{font-size:10px;font-weight:800;border:1px solid currentColor;border-radius:5px;padding:1px 6px}
.xname{font-weight:800;margin-top:8px}.xmeta{color:var(--muted);font-size:12.5px}.mono{font-family:Consolas,monospace}.xbig{font-size:32px;font-weight:900;margin-top:8px;letter-spacing:-.02em;font-variant-numeric:tabular-nums}.xlab{font-size:11px;color:var(--faint);font-weight:700}
.xfoot{border-top:1px solid var(--line);margin-top:8px;padding-top:6px;color:var(--faint);font-size:11px}.notes{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.note{background:var(--panel);border:1px solid var(--line);border-left:5px solid;border-radius:14px;padding:14px 16px}.ntag{display:inline-block;font-size:11px;font-weight:800;border-radius:999px;padding:2px 9px}
.ntitle{font-weight:800;font-size:15px;margin:8px 0 4px}.nbody{color:var(--muted);font-size:13px;margin-bottom:6px}.chip{display:inline-block;font:11.5px Consolas,monospace;border:1px solid;border-radius:6px;padding:2px 7px;margin:3px 4px 0 0;background:var(--chip);color:var(--ink)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px;box-shadow:var(--shadow)}
.ctools{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-bottom:10px}.seg{display:inline-flex}.seg button{background:var(--soft);color:var(--muted);border:1px solid var(--line);padding:6px 14px;cursor:pointer;font-weight:700;font:inherit;font-weight:700}
.seg button[aria-pressed=true]{background:var(--accent);color:#fff;border-color:var(--accent)}[data-theme=dark] .seg button[aria-pressed=true]{color:#06142A}.seg button:first-child{border-radius:8px 0 0 8px}.seg button:last-child{border-radius:0 8px 8px 0}
.lgd{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}.lg{display:inline-flex;gap:6px;align-items:center;background:transparent;border:1px solid var(--line);border-radius:999px;padding:4px 10px;cursor:pointer;color:var(--ink);font:inherit;font-size:12px}.lg[aria-pressed=false]{opacity:.5;text-decoration:line-through}.lg i{width:10px;height:10px;border-radius:50%;display:inline-block}
.cw{position:relative;background:var(--soft);border:1px solid var(--line);border-radius:12px;padding:6px}.bscroll{overflow:auto;overscroll-behavior:contain}.plot{display:block;max-width:100%}.axis{display:block}
.band{fill:transparent}.band.flag{fill:var(--flagtint)}.band.hot{fill:var(--hot)}.band.sel{fill:var(--seltint);stroke:var(--accent);stroke-width:1.5}
.bl{font:12px 'Segoe UI',system-ui,sans-serif;fill:var(--ink)}.b{font-weight:700}.vt{font:11px 'Segoe UI',system-ui,sans-serif;fill:var(--ink)}.fl{font:700 11px 'Segoe UI',system-ui,sans-serif;fill:var(--flag)}.mt{font:italic 11px 'Segoe UI',system-ui,sans-serif;fill:var(--muted)}.ax{font:11px 'Segoe UI',system-ui,sans-serif;fill:var(--faint)}
.grid{stroke:var(--line)}.tick{stroke:var(--faint)}.hp0{fill:var(--hatch-bg)}.hp1{stroke:var(--hatch-fg);stroke-width:3}.hatch{fill:url(#hatchp)}.ln{stroke-width:2.4;stroke-linejoin:round;stroke-linecap:round}.pt{fill:var(--panel);stroke-width:1.8}.pt.on{stroke-width:2.6}
.xh{stroke:var(--muted);stroke-width:1;stroke-dasharray:3 3}.xh.sel{stroke:var(--accent);stroke-dasharray:none;stroke-width:1.6}.fbandc{fill:var(--flagtint)}.xl{font:700 12px 'Segoe UI',system-ui,sans-serif;fill:var(--ink)}
.tip{position:absolute;display:none;pointer-events:none;background:var(--tipbg);color:var(--tipfg);border-radius:10px;padding:8px 11px;font-size:12px;box-shadow:0 6px 22px #00000040;z-index:5;max-width:320px;line-height:1.45}
.tt-h{font-weight:800;font-size:13px;overflow-wrap:anywhere}.tt-k{opacity:.85;margin-bottom:3px}.tt-r{display:flex;gap:6px;align-items:center}.tt-r i{width:9px;height:9px;border-radius:50%;flex:none}.tt-r span{margin-left:auto;padding-left:10px;font-variant-numeric:tabular-nums}.tt-d{border-top:1px solid #ffffff44;margin-top:4px;padding-top:4px;font-weight:700}
[data-theme=dark] .tt-d{border-top-color:#00000033}
.hint{color:var(--faint);font-size:12px;margin-top:8px}.pin{margin-top:8px;min-height:24px}
.fbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px}.fbar input{flex:1;min-width:200px;border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:10px;padding:8px 12px;font-size:13px}
.chip2,.fbar select{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:999px;padding:6px 12px;cursor:pointer;font:inherit;font-weight:600;font-size:12.5px}.fbar select{border-radius:10px}.chip2 .n{opacity:.75;font-variant-numeric:tabular-nums}
.chip2[aria-pressed=true]{background:var(--accent);color:#fff;border-color:var(--accent)}[data-theme=dark] .chip2[aria-pressed=true]{color:#06142A}.cnt{color:var(--faint);font-size:12px}
.selchip{background:var(--seltint);color:var(--ink);border:1px solid var(--accent);border-radius:999px;padding:5px 12px;cursor:pointer;font:inherit;font-size:12.5px;display:inline-block}.selwrap{display:inline-block}
.tw{overflow:auto;max-height:620px;border:1px solid var(--line);border-radius:12px;background:var(--panel)}table{border-collapse:separate;border-spacing:0;width:100%;font-size:12.5px}
th{position:sticky;top:0;background:var(--soft);color:var(--muted);font-size:11px;padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;z-index:2;white-space:nowrap}th.nm{text-align:left}th[aria-sort] .sb::after{content:attr(data-d);}
th[aria-sort=ascending] .sb::after{content:' \\25B2'}th[aria-sort=descending] .sb::after{content:' \\25BC'}.sb{background:none;border:0;color:inherit;font:inherit;font-weight:700;cursor:pointer;padding:2px}
.sidehead{text-align:center;border-top:3px solid;font-size:12.5px;color:var(--ink)}td{padding:6px 8px;border-bottom:1px solid var(--line);white-space:nowrap}tr.r{height:50px}tr.r:hover td{background:var(--hot)}tr.r.sel td{background:var(--seltint)}
.nm{text-align:left}.rowbtn{background:none;border:0;font:inherit;font-weight:700;color:var(--ink);cursor:pointer;padding:0;text-align:left}.rowbtn:hover{text-decoration:underline}
.num{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink)}.num.cur{background:var(--soft)}.hot{background:var(--hotbg)!important;color:var(--flag);font-weight:800;outline:1px solid var(--flag);outline-offset:-1px}.dl{font-size:10px}
.missing{text-align:center;color:var(--flag);font-weight:800;font-size:11px;background:repeating-linear-gradient(135deg,var(--hatch-bg) 0 8px,transparent 8px 16px)}
.res{text-align:right}.okc{color:var(--ok)}.badc{color:var(--flag)}.sub{color:var(--faint);font-size:11px}.empty{text-align:center;padding:24px;color:var(--faint)}
footer{color:var(--faint);font-size:12px;display:flex;justify-content:space-between;border-top:1px solid var(--line);margin-top:24px;padding-top:12px}
@media print{body{background:#fff;color:#000}.noprint,.tbtn,.fbar,.ctools,.hint,.tip{display:none!important}.tw,.bscroll{max-height:none!important;overflow:visible!important}header{-webkit-print-color-adjust:exact;print-color-adjust:exact}.cw,.panel,.xcard,.note,.warn{break-inside:avoid;-webkit-print-color-adjust:exact;print-color-adjust:exact}th{position:static}}
@media (max-width:760px){.wrap{padding:0 14px 30px}h1{font-size:22px}.hrow{flex-direction:column}.lgd{margin-left:0}}
"""


def build_html(res: Dict[str, Any]) -> bytes:
    sides = res["sides"]
    cmp_ = res.get("compare")
    mode = "Extract comparison" if cmp_ else "Extract profile"
    same_table = len({_side_title(s) for s in sides}) == 1
    title = _side_title(sides[0]) if same_table else " vs ".join(_side_title(s) for s in sides)
    stamp = datetime.now().strftime('%m/%d/%Y %H:%M')
    sub = " · ".join(f"{s['label']}" for s in sides) + f" · generated {stamp}" + (f" · difference threshold {cmp_['threshold']:g} pp" if cmp_ else "")
    summary = cmp_["summary"] if cmp_ else (f"Profile of {sides[0]['label']} across {len(sides[0]['columns'])} columns ({_filters_text(sides[0])}). "
                                            f"{sum(1 for c in sides[0]['columns'] if (c.get('neg_pct') or 0) > 0)} contain negative values · "
                                            f"{sum(1 for c in sides[0]['columns'] if (c.get('zero_pct') or 0) >= 50)} are 50%+ zero. Only one side, so there is no comparison.")
    notes = res.get("notes") or []
    payload = _payload(res)

    def card(s, i):
        bg, fg = ENV_COLOR.get(str(s.get("env", "")).upper(), ("#E2E8F0", "#334155"))
        ref = '<span class="ref">Reference</span>' if cmp_ and i == len(sides) - 1 else ""
        return (f'<div class="xcard" style="border-top-color:{SIDE_COLOR[i % 4]}"><div class="xtop"><span class="env" style="background:{bg};color:{fg}">{_e(s.get("env"))}</span>{ref}</div>'
                f'<div class="xname">{_e(s["label"])}</div><div class="xmeta mono">{_e(_side_title(s))}</div><div class="xmeta">{_e(_filters_text(s))}</div>'
                f'<div class="xbig" data-n="{int(s.get("total_rows") or 0)}">{int(s.get("total_rows") or 0):,}</div><div class="xlab">Total rows</div><div class="xmeta"><b>{len(s["columns"])}</b> columns</div>'
                f'<div class="xmeta">Extracted {_e(s.get("extracted_at", ""))}</div><div class="xfoot">{_e(s.get("connection") or "default connection")}</div></div>')
    tone_css = {"action": ("#B45309", "#FFFBEB"), "review": ("#B42318", "#FEF2F2"), "info": ("#0B66C3", "#EFF6FF"), "ok": ("#047857", "#ECFDF5")}

    def note_card(n):
        edge, soft = tone_css.get(n.get("tone"), tone_css["info"])
        chips = "".join(f'<span class=chip style="border-color:{edge}">{_e(c)}</span>' for c in n.get("chips") or [])
        return (f'<div class="note" style="border-left-color:{edge}"><div class="ntag" style="color:{edge};background:{soft}">{_e(n["tag"])}</div>'
                f'<div class="ntitle">{_e(n["title"])}</div><div class="nbody">{_e(n.get("body"))}</div><div>{chips}</div></div>')
    ncards = "".join(note_card(n) for n in notes)
    warns = "".join(f'<div class="warn" role="alert"><div><b>{_e(s["label"])}</b> has no rows for the selected dates: {"the comparison below is not meaningful." if cmp_ else "the statistics below are empty."}'
                    f'<span class="sub">{_e(_side_title(s))} · {_e(_filters_text(s))}. Change the dates and run the comparison again.</span></div></div>' for s in sides if not int(s.get("total_rows") or 0))
    has_vol = len({v["day"] for s in sides for v in s.get("volume") or []}) >= 2
    wave = ('<svg viewBox="0 0 2000 34" preserveAspectRatio="none" aria-hidden="true"><path d="' + " ".join(f"{'M' if i == 0 else 'L'}{i * 20} {17 + 9 * math.sin(i / 3.1) * math.cos(i / 11):.1f}" for i in range(101))
            + '" fill="none" stroke="#38BDF8" stroke-width="2" opacity=".8"/>' + "".join(f'<circle cx="{cx}" cy="17" r="4" fill="{c}"/>' for cx, c in ((300, "#fff"), (650, "#22C55E"), (1300, "#fff"), (1650, "#22C55E"))) + "</svg>")
    flagged = [r for r in payload["rows"] if r["st"] not in ("match", "profile")]
    noscript = ("<noscript><div class=warn role=alert><div>This report is interactive and needs JavaScript. " + (f"{len(flagged)} columns differ or are missing: " + ", ".join(_e(r["n"]) for r in flagged[:40]) + "." if flagged else "")
                + "</div></div></noscript>")
    page = f"""<!doctype html><html lang=en data-theme=light><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{_e(title)} · {mode}</title>
<script>try{{var t=localStorage.getItem('spectrum-compare-theme');if(t!=='dark'&&t!=='light')t=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';document.documentElement.setAttribute('data-theme',t)}}catch(e){{}}</script>
<style>{_CSS}</style></head><body>
<header><div class=wrap><div class=hrow><div class=brand><div class=logo aria-hidden=true>S</div><div><div class=eyebrow>Spectrum · Data compare · {mode}</div><h1>{_e(title)}</h1><div class=hsub>{_e(sub)}</div></div></div>
<button id=theme class="tbtn noprint" type=button aria-pressed=false>Dark theme</button></div>
<div class=wave>{wave}</div><div class=summary>{_e(summary)}</div></div></header>
<div class=wrap>{noscript}{warns}<h2>Extracts</h2><p class=lead>One card per side (table · environment · date filters).{' Compared against the reference on the right.' if cmp_ else ''}</p><div class=xcards>{"".join(card(s, i) for i, s in enumerate(sides))}</div>
<h2>Notes</h2><p class=lead>{'Summary of the differences found in this comparison' if cmp_ else 'What stands out in this extract'}</p><div class=notes>{ncards}</div>
{('<h2>Row volume by day</h2><p class=lead>Rows for each side across the chosen dates. Hover a day for the numbers, click a day to pin it.</p><div class=panel id=vol></div>') if has_vol else ''}
<h2>Column profile</h2><p class=lead>{'Each bar or point is one column, one colour per side. Where the sides sit on top of each other, they match.' if cmp_ else 'Each bar or point is one column.'} Click a column to show only that column in the table below.</p>
<div class=panel><div class=fbar id=fbar role=search aria-label="Filter columns"></div><div id=chartbox></div></div>
<h2>{'Side-by-side comparison' if cmp_ else 'Column statistics'}</h2><p class=lead>TOTAL_ROWS · NEG_PCT · NULL_PCT · ZERO_PCT per side{', compared with the reference. Red cells differ by ' + format(cmp_['threshold'], 'g') + ' pp or more.' if cmp_ else '.'} Click a column name to focus it; click a header to sort.</p>
<div class=panel id=tablebox></div>
<footer><span>Spectrum Resiliency Studio · Data compare</span><span>Generated {stamp} · read-only queries</span></footer></div>
<script type="application/json" id="payload">{_json_for_script(payload)}</script><script>{_report_js()}</script></body></html>"""
    return page.encode("utf-8")


# ------------------------------------------------------------------ other formats
def _chart_png(sides: List[Dict[str, Any]], names: List[str], flagged: set) -> bytes:
    from .predictive import _plt, _save
    plt = _plt()
    fig, axes = plt.subplots(3, 1, figsize=(11, 7.5), sharex=True)
    for ax, (m, lbl) in zip(axes, METRICS):
        for si, s in enumerate(sides):
            by = {c["name"]: c for c in s["columns"]}
            xs = [i for i, n in enumerate(names) if n in by and by[n].get(m) is not None]
            ax.plot(xs, [by[names[i]][m] for i in xs], marker="o", ms=3, lw=1.8, ls="--" if si else "-", color=["#16A34A", "#0891B2", "#DB2777"][si % 3], label=s["label"])
        for i, n in enumerate(names):
            if n in flagged:
                ax.axvspan(i - .4, i + .4, color="#F472B6", alpha=.15, lw=0)
        ax.set_ylabel(lbl)
        ax.grid(axis="y", color="#E2E8F0")
    axes[0].legend(frameon=False, fontsize=8, ncol=3, loc="upper left")
    axes[-1].set_xticks(range(len(names)))
    axes[-1].set_xticklabels(names, rotation=70, fontsize=6.5, ha="right")
    fig.tight_layout()
    return _save(fig, "png")


def model(res: Dict[str, Any]) -> Dict[str, Any]:
    B = report_kit.B
    sides = res["sides"]
    cmp_ = res.get("compare")
    names = [r["name"] for r in cmp_["rows"]] if cmp_ else [c["name"] for c in sides[0]["columns"]]
    flagged = {r["name"] for r in cmp_["rows"] if r["status"] != "match"} if cmp_ else set()
    cols = ["Column", "Kind"]
    for s in sides:
        cols += [f"{s['label']} rows", f"{s['label']} null %", f"{s['label']} neg %", f"{s['label']} zero %"]
    rows = []
    for r in (cmp_["rows"] if cmp_ else [{"name": c["name"], "kind": c["kind"], "a": c} for c in sides[0]["columns"]]):
        line = [r["name"], r["kind"]]
        for i in range(len(sides)):
            c = r.get("a") if i == 0 else r.get("b")
            line += ([c["total_rows"], c.get("null_pct"), c.get("neg_pct"), c.get("zero_pct")] if c else ["missing", "", "", ""])
        if cmp_:
            line.append("match" if r["status"] == "match" else f"differs {r['max_diff_pp']:g} pp" if r["status"] == "differs" else "missing")
        rows.append(line)
    if cmp_:
        cols.append("Result")
    notes = res.get("notes") or []
    secs = [{"title": "Extracts", "blocks": [{"type": "table", "sheet": "Extracts", "columns": ["Side", "Environment", "Table", "Date filters", "Total rows", "Columns"],
                                              "rows": [[s["label"], s.get("env"), _side_title(s), _filters_text(s), s["total_rows"], len(s["columns"])] for s in sides]}]},
            {"title": "Notes", "blocks": [{"type": "bullets", "items": [f"{n['title']}" + (f": {', '.join(n['chips'][:10])}" if n.get("chips") else "") for n in notes]}]},
            {"title": "Column profile", "blocks": [{"type": "image", "png": _chart_png(sides, names[:70], flagged)}]},
            {"title": "Side-by-side comparison" if cmp_ else "Column statistics", "blocks": [{"type": "table", "sheet": "Columns", "columns": cols, "rows": rows, "tone_col": len(cols) - 1 if cmp_ else None}]}]
    if any(s.get("volume") for s in sides):
        secs.insert(2, {"title": "Row volume by day", "blocks": [{"type": "table", "sheet": "Volume", "columns": ["Day"] + [s["label"] for s in sides],
                                                                  "rows": [[d] + [next((v["rows"] for v in s.get("volume") or [] if v["day"] == d), "") for s in sides]
                                                                           for d in sorted({v["day"] for s in sides for v in s.get("volume") or []})]}]})
    c = cmp_["counts"] if cmp_ else {}
    kpis = [(f"{s['label']} rows", f"{s['total_rows']:,}", B["blue"] if i == 0 else B["cyan"]) for i, s in enumerate(sides)]
    if cmp_:
        kpis += [("Match", c["match"], B["ok"]), ("Differ", c["differs"], B["bad"]), ("Missing", c["only_a"] + c["only_b"], B["warn"])]
    title = _side_title(sides[0]) if len({_side_title(s) for s in sides}) == 1 else " vs ".join(_side_title(s) for s in sides)
    return {"title": title, "kind": "Data compare · " + ("extract comparison" if cmp_ else "extract profile"),
            "subtitle": " · ".join(s["label"] for s in sides) + f" · {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            "banner": {"text": cmp_["summary"] if cmp_ else f"Profile of {sides[0]['label']}: {sides[0]['total_rows']:,} rows, {len(sides[0]['columns'])} columns."},
            "kpis": kpis, "sections": secs}


def build(res: Dict[str, Any], fmt: str) -> bytes:
    return build_html(res) if fmt == "html" else report_kit.build(model(res), fmt)
