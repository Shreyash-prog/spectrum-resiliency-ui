"""Verity Loop report (verity-v1): one model, four formats.

build(run, fmt) -> (bytes, media_type, filename) for fmt in html | pdf | xlsx | pptx.
`run` is the finished loop as the browser holds it; the forecast part is
computed in Python (services/predictive) and its charts are drawn with
matplotlib. Wording comes from the run's numbers, never invented.
"""
from __future__ import annotations

import base64
import html
import io
import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

from . import predictive as pr
from .glean_prompt import explain_test

BRAND = {"navy": "0B1F3A", "blue": "0B66C3", "violet": "7C3AED", "cyan": "06B6D4", "ok": "059669", "bad": "DC2626",
         "warn": "D97706", "muted": "64748B", "ink": "0F172A", "line": "E2E8F0", "soft": "F1F5F9"}
STATUS = {"pass": ("Passed", BRAND["ok"]), "fail": ("Failed", BRAND["bad"]), "error": ("Could not run", BRAND["warn"]), "unknown": ("Unknown", BRAND["muted"])}
VERDICT = {"keep": BRAND["ok"], "fix": BRAND["warn"], "drop": BRAND["bad"]}
VALIDATOR = {"ok": ("Clean", BRAND["ok"]), "corrected": ("Corrected", BRAND["blue"]), "repair": ("Sent back", BRAND["warn"]), "blocked": ("Blocked", BRAND["bad"])}


def _model(run: Dict[str, Any]) -> Dict[str, Any]:
    o = run.get("opts") or {}
    # every test explains itself (older runs did not carry the explanation, so work it out here)
    entries = [{**e, "about": e.get("about") or explain_test(e)} for e in run.get("entries") or []]
    n = {k: sum(1 for e in entries if e.get("status") == k) for k in ("pass", "fail", "error")}
    fc = run.get("forecast") or {}
    areas = run.get("areas") or []
    covered = [a for a in areas if a.get("covered_by")]
    issues = list(run.get("issues") or [])
    if not issues:   # runs from before 2.5.3 stopped at the first failing step: say where
        issues = [str(e.get("text")) for e in run.get("events") or [] if e.get("kind") == "error" and str(e.get("text")) != "Stopped."]
    vol, drift, out = fc.get("volume") or {}, fc.get("drift") or [], fc.get("outlook") or {}
    secs = max(0, int(((run.get("finishedAt") or 0) - (run.get("startedAt") or 0)) / 1000))
    w = run.get("window") or None
    return {
        "title": f"Verity Loop QA report: {o.get('schema', '')}.{o.get('table', '')}",
        "subtitle": f"{o.get('env', '')} · {datetime.now().strftime('%Y-%m-%d %H:%M')} · {run.get('rounds', 1)} round(s) · {secs // 60} min {secs % 60} s",
        "scope": (f"Date window {w['from']} to {w['to']} on {w['column']}" + (" (chosen by the Studio: " + w.get("reason", "") + ")" if w.get("auto") else "")) if w else "Whole table",
        "kpis": [("Passed", n["pass"], BRAND["ok"]), ("Failed", n["fail"], BRAND["bad"]), ("Could not run", n["error"], BRAND["warn"]),
                 ("Areas covered", f"{len(covered)} of {len(areas)}" if areas else "n/a", BRAND["blue"]),
                 ("Health outlook", f"{out['score']}/100" if out.get("score") is not None else "n/a", BRAND["violet"])],
        "areas": areas, "ceiling": run.get("ceiling"), "skipped": run.get("skipped") or [], "issues": issues,
        "forecast_note": "" if out else ("The Forecaster did not run in this session" + (f" ({issues[-1]})" if issues else "") + ", so there is no volume forecast or outlook score."),
        "verdict": ("All tests passed" if not n["fail"] and not n["error"] else f"{n['fail']} test(s) found problems" if n["fail"] else "Some tests could not run"),
        "verdict_color": BRAND["ok"] if not n["fail"] and not n["error"] else BRAND["bad"] if n["fail"] else BRAND["warn"],
        "planner": run.get("summary") or "", "critic": run.get("overall") or "",
        "findings": run.get("findings") or [], "unverified": run.get("unverified") or [],
        "missing": run.get("missing") or [], "entries": entries, "verdicts": run.get("verdicts") or {},
        "covers": {tid: [a["title"] for a in areas if tid in (a.get("covered_by") or [])] for tid in {e.get("id") for e in entries}},
        "validation": run.get("validation") or [], "events": run.get("events") or [], "dropped": run.get("dropped") or [],
        "rejected": run.get("rejected") or [], "vol": vol, "drift": drift, "outlook": out, "n": n,
    }


def _case(m: Dict[str, Any], e: Dict[str, Any]) -> Dict[str, Any]:
    """Everything one test case shows: result, expectation, SQL that ran, what Claude wrote, sample rows."""
    v = next((d for d in m["validation"] if d.get("id") == e.get("id")), None) or {}
    smp = e.get("sample") or {}
    cols = [str(c) for c in smp.get("columns") or []]
    raw = (smp.get("rows") or [])[:5]
    if not cols and raw and isinstance(raw[0], dict):
        cols = [str(k) for k in raw[0]]
    # Oracle samples are {column: value} maps; older/demo ones are plain lists
    rows = [[_cell(r.get(c)) for c in cols] if isinstance(r, dict) else [_cell(x) for x in r] for r in raw]
    return {"label": {"pass": "PASS", "fail": "FAIL", "error": "COULD NOT RUN"}.get(e.get("status"), "UNKNOWN"),
            "color": STATUS.get(e.get("status"), STATUS["unknown"])[1], "verdict": m["verdicts"].get(e.get("id")) or {},
            "original": v.get("original") if v.get("status") in ("corrected", "repair") or v.get("earlier") else None,
            "fixes": v.get("fixes") or [], "columns": cols, "rows": rows, "about": e.get("about") or explain_test(e),
            "covers": m.get("covers", {}).get(e.get("id")) or []}


def _cell(v: Any) -> str:
    return "" if v is None else str(v)


def _name(e) -> str:
    return {"studio": "Studio"}.get(e, str(e).replace("_", " ").title())


# ------------------------------------------------------------------ HTML
def _html(m: Dict[str, Any]) -> bytes:
    esc = html.escape

    def svg(b):
        return b.decode("utf-8", "replace").split("?>", 1)[-1] if b else ""

    def pill(text, color):
        return f'<span class="pill" style="background:#{color}1a;color:#{color};border-color:#{color}55">{esc(str(text))}</span>'
    kpis = "".join(f'<div class="kpi" style="border-top-color:#{c}"><div class="k">{esc(k)}</div><div class="v" style="color:#{c}">{esc(str(v))}</div></div>' for k, v, c in m["kpis"])
    rows = "".join(
        f"<tr><td>{pill(*STATUS.get(e.get('status'), STATUS['unknown']))}</td><td><b>{esc(e.get('title', ''))}</b><div class='sub'>{esc(e.get('id', ''))} · {esc(e['about']['kind'])} · {esc(e.get('severity', ''))}</div></td>"
        f"<td>{pill(m['verdicts'][e['id']]['verdict'], VERDICT[m['verdicts'][e['id']]['verdict']]) + '<div class=sub>' + esc(m['verdicts'][e['id']].get('reason', '')) + '</div>' if e.get('id') in m['verdicts'] else '-'}</td>"
        f"<td>{esc(e.get('error') or e.get('observed') or '')}</td></tr>" for e in m["entries"])
    doc_rows = "".join(
        f"<tr><td>{esc(d.get('id', ''))}</td><td>{pill(*VALIDATOR.get(d.get('status'), VALIDATOR['ok']))}</td><td>{'<br>'.join(esc(x) for x in d.get('fixes') or []) or '-'}</td>"
        f"<td>{'<br>'.join(esc(x) for x in d.get('issues') or []) or '-'}{''.join('<div class=sub>Round ' + str(i + 1) + ': ' + esc('; '.join(x.get('issues') or [])) + '</div>' for i, x in enumerate(d.get('earlier') or []))}"
        f"{('<div class=bad>Invented by Claude: ' + esc(', '.join(sorted(set(d.get('hallucinated') or []) | {h for x in d.get('earlier') or [] for h in x.get('hallucinated') or []}))) + '</div>') if (d.get('hallucinated') or any(x.get('hallucinated') for x in d.get('earlier') or [])) else ''}</td></tr>" for d in m["validation"])
    drift_rows = "".join(
        f"<tr><td class=mono>{esc(d['column'])}</td><td>{esc(d['metric'])}</td><td>{d['current_pct']}%</td><td>{d['slope_pct_per_day']:+.4f}</td><td>{d['threshold_pct']}%</td>"
        f"<td>{d['days_to_threshold'] if d['days_to_threshold'] is not None else '-'}</td><td>{pill(d['risk'], {'high': BRAND['bad'], 'medium': BRAND['warn'], 'low': BRAND['ok']}[d['risk']])}</td></tr>" for d in m["drift"][:20])
    timeline = "".join(f"<li><b>{esc(_name(e.get('from')))}{(' → ' + esc(_name(e.get('to')))) if e.get('to') else ''}</b> {esc(e.get('text', ''))}</li>" for e in m["events"])
    def card(e):
        c = _case(m, e)
        rows = ""
        if c["rows"]:
            rows = (f"<div class=sub style='margin-top:8px'>Sample rows ({len(c['rows'])} of {esc(str(e.get('rows_returned') if e.get('rows_returned') is not None else len(c['rows'])))})</div>"
                    "<div class=smpw><table class=smp><tr>" + "".join(f"<th>{esc(h)}</th>" for h in c["columns"]) + "</tr>"
                    + "".join("<tr>" + "".join(f"<td>{esc(x)}</td>" for x in r) + "</tr>" for r in c["rows"]) + "</table></div>")
        ab = c["about"]
        about = (f"<div class=about><div><b>What it checks · {esc(ab['kind'])}</b>{esc(ab['checks'])}</div><div><b>Why it matters</b>{esc(ab['matters'] or '-')}</div>"
                 f"<div><b>How to read the result</b>{esc(ab['read'])}</div></div>")
        covers = f"<div class=sub><b>Covers:</b> {esc('; '.join(c['covers']))}</div>" if c["covers"] else ""
        glean = (f"<details><summary>Claude wrote (before the SQL Validator)</summary><pre>{esc(c['original'])}</pre><ul>{''.join('<li>' + esc(f) + '</li>' for f in c['fixes'])}</ul></details>") if c["original"] else ""
        verdict = f"<div class=sub><b>Critic:</b> {esc(c['verdict'].get('verdict', ''))} - {esc(c['verdict'].get('reason', ''))}</div>" if c["verdict"] else ""
        return (f"<div class=case style='border-left-color:#{c['color']}'><div class=ch><span class=big style='background:#{c['color']}'>{c['label']}</span>"
                f"<div><b>{esc(e.get('id', ''))} · {esc(e.get('title', ''))}</b><div class=sub>{esc(c['about']['kind'])} · {esc(e.get('severity', ''))}</div></div></div>{about}"
                f"<div class=eo><div><span class=sub>Expected</span><br><b>{esc(e.get('expected') or '-')}</b></div><div><span class=sub>Observed</span><br><b>{esc(e.get('error') or e.get('observed') or '-')}</b></div>"
                f"<div><span class=sub>Rows / time</span><br><b>{esc(str(e.get('rows_returned') if e.get('rows_returned') is not None else '-'))} · {esc(str(e.get('runtime_ms') or 0))} ms</b></div></div>"
                f"{covers}{verdict}<div class=sub style='margin-top:6px'>SQL that ran</div><pre>{esc(e.get('sql', ''))}</pre>{rows}{glean}</div>")
    sqls = "".join(card(e) for e in m["entries"])
    issues_html = ('<section class=issues><h2>Steps that did not finish</h2><p class=sub>Every test that ran is reported below; these steps added nothing to this report.</p><ul>'
                   + ''.join('<li>' + esc(x) + '</li>' for x in m['issues']) + '</ul></section>') if m['issues'] else ''
    status_of = {e.get("id"): e.get("status") for e in m["entries"]}

    def tests_cell(a):
        ids = a.get("covered_by") or []
        if not ids:
            return pill("not tested" if a.get("required") else "not tested (optional)", BRAND["bad"] if a.get("required") else BRAND["muted"])
        return " ".join(pill(i, STATUS.get(status_of.get(i), STATUS["unknown"])[1]) for i in ids)
    coverage_html = ('<section><h2>Coverage</h2><p class=sub>The Studio listed these areas from the table profile; Claude planned as many tests as it took to cover them'
                     + (f' (safety ceiling {m["ceiling"]})' if m.get("ceiling") else '') + '. A test counts only if it ran.</p><table class=cov><tr><th>Area</th><th>Columns</th><th>Tests</th></tr>'
                     + ''.join(f"<tr><td><b>{esc(a.get('title', ''))}</b><div class=sub>{esc(a.get('id', ''))} · {esc(a.get('category', ''))} · {'required' if a.get('required') else 'optional'}</div></td>"
                               f"<td class=mono style='font-size:11.5px'>{esc(', '.join((a.get('columns') or [])[:14]))}{' +' + str(len(a.get('columns') or []) - 14) if len(a.get('columns') or []) > 14 else ''}</td><td>{tests_cell(a)}</td></tr>" for a in m['areas'])
                     + '</table>' + (('<p class=sub>Skipped by Claude: ' + esc('; '.join(x.get('item', '') + (' (' + x.get('why', '') + ')' if x.get('why') else '') for x in m['skipped'])) + '</p>') if m['skipped'] else '')
                     + '</section>') if m['areas'] else ''

    vol = m["vol"]
    css = f"""body{{font:14px/1.55 'Segoe UI',system-ui,sans-serif;color:#{BRAND['ink']};margin:0;background:#F8FAFC}}
.wrap{{max-width:1100px;margin:0 auto;padding:0 24px 48px}}header{{background:linear-gradient(120deg,#{BRAND['navy']},#2B1A6B 60%,#{BRAND['blue']});color:#fff;padding:32px 24px;margin-bottom:24px}}
header h1{{margin:0;font-size:26px}}header p{{margin:6px 0 0;opacity:.8}}.verdict{{display:inline-block;margin-top:14px;padding:6px 14px;border-radius:999px;font-weight:700;background:#fff;color:#{m['verdict_color']}}}
.kpis{{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:20px}}.kpi{{background:#fff;border:1px solid #{BRAND['line']};border-top:4px solid;border-radius:14px;padding:12px}}
.k{{font-size:12px;color:#{BRAND['muted']}}}.v{{font-size:26px;font-weight:800}}section{{background:#fff;border:1px solid #{BRAND['line']};border-radius:16px;padding:18px 20px;margin-bottom:18px}}
h2{{font-size:17px;margin:0 0 10px}}table{{width:100%;border-collapse:collapse;font-size:13px}}th{{text-align:left;color:#{BRAND['muted']};font-weight:600;border-bottom:1px solid #{BRAND['line']};padding:6px}}
td{{border-bottom:1px solid #{BRAND['soft']};padding:7px 6px;vertical-align:top}}tr:nth-child(even) td{{background:#FAFBFF}}.sub{{font-size:11.5px;color:#{BRAND['muted']}}}
.pill{{display:inline-block;padding:1px 9px;border-radius:999px;border:1px solid;font-size:12px;font-weight:600;white-space:nowrap}}.bad{{color:#{BRAND['bad']};font-weight:600}}
pre{{background:#{BRAND['soft']};padding:10px;border-radius:10px;font-size:12px;white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere}}
.smpw{{overflow:auto;max-height:260px;border:1px solid #{BRAND['line']};border-radius:10px;margin-top:4px}}.smp th,.smp td{{white-space:nowrap}}
.about{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:10px 0 4px;font-size:12.5px;color:#334155}}.about b{{display:block;color:#{BRAND['ink']};font-size:12px;margin-bottom:2px}}
td{{overflow-wrap:anywhere}}.issues{{border:1px solid #{BRAND['warn']}55;background:#FFFBEB}}.cov td{{vertical-align:top}}
@media (max-width:820px){{.kpis,.about,.eo{{grid-template-columns:1fr 1fr}}}}.mono{{font-family:Consolas,monospace}}ul{{margin:6px 0;padding-left:20px}}
.chart svg{{width:100%;height:auto}}.case{{border:1px solid #{BRAND['line']};border-left:6px solid;border-radius:12px;padding:12px 14px;margin:12px 0;background:#fff}}
.ch{{display:flex;gap:12px;align-items:center}}.big{{color:#fff;font-weight:800;border-radius:8px;padding:6px 12px;font-size:13px;letter-spacing:.02em;white-space:nowrap}}
.eo{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:10px 0;padding:8px 10px;background:#{BRAND['soft']};border-radius:10px}}
.smp{{font-size:11.5px;margin-top:6px}}.smp th{{background:#{BRAND['soft']}}}details summary{{cursor:pointer;color:#{BRAND['blue']};font-size:12.5px;margin-top:6px}}.outlook{{font-size:40px;font-weight:800;color:#{BRAND['violet']}}}"""
    body = f"""<header><div class="wrap" style="padding:0"><h1>{esc(m['title'])}</h1><p>{esc(m['subtitle'])} · {esc(m['scope'])}</p><span class="verdict">{esc(m['verdict'])}</span></div></header>
<div class="wrap"><div class="kpis">{kpis}</div>{issues_html}
<section><h2>What the loop concluded</h2>{('<p><b>Planner:</b> ' + esc(m['planner']) + '</p>') if m['planner'] else ''}{('<p><b>Critic:</b> ' + esc(m['critic']) + '</p>') if m['critic'] else ''}
{('<p class=bad>Real data problems, each proven by a failing test:</p><ul>' + ''.join('<li>' + esc(f) + '</li>' for f in m['findings']) + '</ul>') if m['findings'] else ''}
{('<p class=sub>Claims Claude made that no test proved (shown for transparency, not counted):</p><ul class=sub>' + ''.join('<li>' + esc(f) + '</li>' for f in m['unverified']) + '</ul>') if m['unverified'] else ''}</section>
<section><h2>Test outcomes</h2><div class="chart">{svg(pr.chart_outcomes(m['entries'], 'svg'))}</div><table><tr><th>Result</th><th>Test</th><th>Critic</th><th>Observed</th></tr>{rows}</table></section>
{coverage_html}<section><h2>Forecast and outlook</h2>{('<p class=sub>' + esc(m['forecast_note']) + '</p>') if m['forecast_note'] else ''}<div style="display:flex;gap:18px;align-items:center"><div class="outlook">{m['outlook'].get('score', '') if m['outlook'] else ''}</div><div><b>{esc(str(m['outlook'].get('band', '')).title())}</b><ul>{''.join('<li>' + esc(x) + '</li>' for x in m['outlook'].get('lines', []))}</ul></div></div>
{('<div class=chart>' + svg(pr.chart_volume(vol, 'svg')) + '</div><p class=sub>Model: ' + esc(vol.get('model', '')) + (f" · backtest error {vol['mape']}%" if vol.get('mape') is not None else '') + '</p>') if vol.get('ok') else '<p class=sub>' + esc(vol.get('reason', 'No date column, so no volume forecast.')) + '</p>'}</section>
{('<section><h2>Column drift (NULL / negative / zero share)</h2><div class=chart>' + svg(pr.chart_drift(m['drift'], 'svg')) + '</div><table><tr><th>Column</th><th>Measure</th><th>Now (7-day median)</th><th>Trend / day</th><th>Threshold</th><th>Days to cross</th><th>Risk</th></tr>' + drift_rows + '</table></section>') if m['drift'] else ''}
{('<section><h2>SQL Validator</h2><p class=sub>Every statement Claude wrote was parsed, fact-checked against the catalog and corrected before it ran.</p><table><tr><th>Test</th><th>Status</th><th>Corrections</th><th>Issues</th></tr>' + doc_rows + '</table></section>') if doc_rows else ''}
{('<section><h2>Still missing</h2><ul>' + ''.join('<li>' + esc(x) + '</li>' for x in m['missing']) + '</ul></section>') if m['missing'] else ''}
<section><h2>How the stations worked it out</h2><ol>{timeline}</ol></section><section><h2>Test cases: SQL that ran and its result</h2><p class=sub>{m['n']['pass']} passed · {m['n']['fail']} failed · {m['n']['error']} could not run. Every statement was read-only and checked by the SQL Validator first.</p>{sqls}</section></div>"""
    return f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{esc(m['title'])}</title><style>{css}</style></head><body>{body}</body></html>".encode()


# ------------------------------------------------------------------ PDF
def _pdf(m: Dict[str, Any]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    C = lambda h: colors.HexColor("#" + h)                                         # noqa: E731
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=12 * mm,
                            title=m["title"], author="Spectrum Resiliency Studio")
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], fontSize=20, textColor=C(BRAND["navy"]), alignment=0, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=13, textColor=C(BRAND["blue"]), spaceBefore=8, spaceAfter=4)
    p = ParagraphStyle("p", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=p, fontSize=7.5, leading=9.5, textColor=C(BRAND["muted"]))
    esc = lambda s: html.escape("" if s is None else str(s))                        # noqa: E731  (0 must print as 0)
    W = landscape(A4)[0] - 28 * mm

    def img(b, h):
        if not b:
            return Spacer(1, 2)
        from reportlab.lib.utils import ImageReader
        ir = ImageReader(io.BytesIO(b))
        iw, ih = ir.getSize()
        return Image(io.BytesIO(b), width=min(W, h * iw / ih), height=min(h, W * ih / iw))

    def table(data, widths, status_col=None, header=BRAND["navy"]):
        t = Table(data, colWidths=widths, repeatRows=1)
        style = [("BACKGROUND", (0, 0), (-1, 0), C(header)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8),
                 ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, C("F5F8FF")]),
                 ("LINEBELOW", (0, 0), (-1, -1), .25, C(BRAND["line"])), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        t.setStyle(TableStyle(style))
        return t

    story = [Paragraph(esc(m["title"]), h1), Paragraph(f"{esc(m['subtitle'])} · {esc(m['scope'])}", small), Spacer(1, 6)]
    kpi = ParagraphStyle("kpi", parent=p, fontSize=8, leading=10)
    kp = [[[Paragraph(f"<font color='#{c}'><b>{esc(v)}</b></font>", ParagraphStyle("kv", parent=p, fontSize=18, leading=22)),
            Paragraph(f"<font color='#{BRAND['muted']}'>{esc(k)}</font>", kpi)] for k, v, c in m["kpis"]]]
    kt = Table(kp, colWidths=[W / 5] * 5)
    kt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), .5, C(BRAND["line"])), ("INNERGRID", (0, 0), (-1, -1), .5, C(BRAND["line"])), ("BACKGROUND", (0, 0), (-1, -1), C("FAFBFF")),
                            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [kt, Spacer(1, 6), Paragraph(f"<font color='#{m['verdict_color']}'><b>{esc(m['verdict'])}</b></font>", p)]
    if m["planner"]:
        story.append(Paragraph(f"<b>Planner:</b> {esc(m['planner'])}", p))
    if m["critic"]:
        story.append(Paragraph(f"<b>Critic:</b> {esc(m['critic'])}", p))
    for f in m["findings"]:
        story.append(Paragraph(f"<font color='#{BRAND['bad']}'>• {esc(f)}</font>", p))
    if m["issues"]:
        story.append(Paragraph(f"<font color='#{BRAND['warn']}'><b>Steps that did not finish</b></font> (every test that ran is still reported):", p))
        story += [Paragraph("• " + esc(x), small) for x in m["issues"]]
    story += [Paragraph("Test outcomes", h2), img(pr.chart_outcomes(m["entries"], "png"), 52 * mm)]
    data = [["Result", "Test", "Severity", "Critic", "Observed"]]
    for e in m["entries"]:
        lab, col = STATUS.get(e.get("status"), STATUS["unknown"])
        v = m["verdicts"].get(e.get("id"))
        data.append([Paragraph(f"<font color='#{col}'><b>{lab}</b></font>", p), Paragraph(f"<b>{esc(e.get('title'))}</b><br/><font size=7 color='#{BRAND['muted']}'>{esc(e.get('id'))} · {esc(e['about']['kind'])}</font>", p),
                     esc(e.get("severity")), Paragraph(f"<font color='#{VERDICT[v['verdict']]}'><b>{v['verdict']}</b></font> {esc(v.get('reason'))}" if v else "-", small),
                     Paragraph(esc(e.get("error") or e.get("observed")), small)])
    story.append(table(data, [22 * mm, 80 * mm, 20 * mm, 75 * mm, W - 197 * mm]))
    if m["areas"]:
        st = {e.get("id"): e.get("status") for e in m["entries"]}
        cov = [["Area", "Columns", "Tests"]]
        for a in m["areas"]:
            ids = a.get("covered_by") or []
            tests = ", ".join(f"<font color='#{STATUS.get(st.get(i), STATUS['unknown'])[1]}'><b>{esc(i)}</b></font>" for i in ids) or \
                (f"<font color='#{BRAND['bad']}'><b>not tested</b></font>" if a.get("required") else "not tested (optional)")
            cov.append([Paragraph(f"<b>{esc(a.get('title'))}</b><br/><font size=7 color='#{BRAND['muted']}'>{esc(a.get('id'))} · {esc(a.get('category'))} · {'required' if a.get('required') else 'optional'}</font>", p),
                        Paragraph(esc(", ".join(a.get("columns") or [])), small), Paragraph(tests, p)])
        story += [Paragraph("Coverage", h2), Paragraph("The Studio listed these areas from the table profile; Claude planned as many tests as it took to cover them. A test counts only if it ran.", small),
                  table(cov, [80 * mm, W - 140 * mm, 60 * mm], header=BRAND["blue"])]
    big = ParagraphStyle("big", parent=p, fontSize=30, leading=34, textColor=C(BRAND["violet"]))
    lines_par = [Paragraph(f"<b>{esc(str(m['outlook'].get('band', '')).title())}</b>", p)] + [Paragraph("• " + esc(x), p) for x in m["outlook"].get("lines", [])]
    ot = Table([[Paragraph(f"<b>{esc(m['outlook'].get('score', '-'))}</b>", big), lines_par]], colWidths=[28 * mm, W - 28 * mm])
    ot.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, -1), C("FAF5FF")), ("BOX", (0, 0), (-1, -1), .5, C(BRAND["line"])), ("TOPPADDING", (0, 0), (-1, -1), 6)]))
    story += ([PageBreak(), Paragraph("Forecast and outlook", h2), ot] if m["outlook"] else [Paragraph("Forecast and outlook", h2), Paragraph(esc(m["forecast_note"]), p)])
    if m["vol"].get("ok"):
        story += [Spacer(1, 4), img(pr.chart_volume(m["vol"], "png"), 70 * mm)]
    if m["drift"]:
        story += [Paragraph("Column drift", h2), img(pr.chart_drift(m["drift"], "png"), 70 * mm)]
    from reportlab.platypus import KeepTogether, Preformatted
    code = ParagraphStyle("code", parent=p, fontName="Courier", fontSize=7.2, leading=8.6, backColor=C(BRAND["soft"]), borderPadding=4)
    story += [PageBreak(), Paragraph("Test cases: SQL that ran and its result", h2)]
    for e in m["entries"]:
        c = _case(m, e)
        head = Table([[Paragraph(f"<font color='white'><b>{c['label']}</b></font>", p),
                       Paragraph(f"<b>{esc(e.get('id'))} · {esc(e.get('title'))}</b>  <font size=7 color='#{BRAND['muted']}'>{esc(c['about']['kind'])} · {esc(e.get('severity'))}</font>", p)]],
                     colWidths=[30 * mm, W - 30 * mm])
        head.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), C(c["color"])), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), .5, C(BRAND["line"]))]))
        ab = c["about"]
        at = Table([[Paragraph(f"<b>What it checks · {esc(ab['kind'])}</b><br/>{esc(ab['checks'])}", small), Paragraph(f"<b>Why it matters</b><br/>{esc(ab['matters'] or '-')}", small),
                     Paragraph(f"<b>How to read the result</b><br/>{esc(ab['read'])}", small)]], colWidths=[W / 3] * 3)
        at.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2)]))
        parts = [head, at, Paragraph(f"<b>Expected:</b> {esc(e.get('expected') or '-')}   <b>Observed:</b> {esc(e.get('error') or e.get('observed') or '-')}"
                                     + (f"   <b>Covers:</b> {esc('; '.join(c['covers']))}" if c["covers"] else ""), p)]
        if c["verdict"]:
            parts.append(Paragraph(f"<b>Critic:</b> {esc(c['verdict'].get('verdict'))} - {esc(c['verdict'].get('reason'))}", small))
        parts.append(Preformatted(str(e.get("sql") or ""), code, maxLineLength=150))
        if c["rows"]:
            # fit the page: at most 8 columns, wrapped; the Excel report has every column
            keep = 8
            cols, extra = c["columns"][:keep], max(0, len(c["columns"]) - keep)
            cell = ParagraphStyle("cell", parent=small, fontSize=6.8, leading=8, textColor=C(BRAND["ink"]))
            data = [[Paragraph(f"<font color='white'><b>{esc(h)}</b></font>", cell) for h in cols]] + [[Paragraph(esc(x[:60]), cell) for x in r[:keep]] for r in c["rows"]]
            parts.append(Paragraph(f"Sample rows ({len(c['rows'])} of {esc(e.get('rows_returned') if e.get('rows_returned') is not None else len(c['rows']))})"
                                   + (f" - first {keep} of {len(c['columns'])} columns; the Excel report has all of them" if extra else ""), small))
            parts.append(table(data, [W / len(cols)] * len(cols), header=BRAND["muted"]))
        if c["original"]:
            parts.append(Paragraph("<b>Claude wrote</b> (corrected by the SQL Validator: " + esc("; ".join(c["fixes"])) + ")", small))
            parts.append(Preformatted(str(c["original"]), code, maxLineLength=150))
        parts.append(Spacer(1, 8))
        story.append(KeepTogether(parts))
    if m["validation"]:
        story += [PageBreak(), Paragraph("SQL Validator", h2)]
        dd = [["Test", "Status", "Corrections", "Issues"]]
        for d in m["validation"]:
            lab, col = VALIDATOR.get(d.get("status"), VALIDATOR["ok"])
            dd.append([esc(d.get("id")), Paragraph(f"<font color='#{col}'><b>{lab}</b></font>", p), Paragraph("<br/>".join(esc(x) for x in d.get("fixes") or []) or "-", small),
                       Paragraph("<br/>".join(esc(x) for x in d.get("issues") or []) or "-", small)])
        story.append(table(dd, [20 * mm, 25 * mm, (W - 45 * mm) / 2, (W - 45 * mm) / 2], header=BRAND["violet"]))
    if m["missing"]:
        story.append(Paragraph("Still missing", h2))
        story += [Paragraph("• " + esc(x), p) for x in m["missing"]]
    story += [Paragraph("How the stations worked it out", h2)] + [Paragraph(f"<b>{esc(_name(e.get('from')))}{(' → ' + esc(_name(e.get('to')))) if e.get('to') else ''}</b> {esc(e.get('text'))}", small) for e in m["events"]]

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFillColor(C(BRAND["blue"]))
        canvas.rect(0, landscape(A4)[1] - 5, landscape(A4)[0], 5, fill=1, stroke=0)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(C(BRAND["muted"]))
        canvas.drawString(14 * mm, 6 * mm, "Spectrum Resiliency Studio · Verity Loop")
        canvas.drawRightString(landscape(A4)[0] - 14 * mm, 6 * mm, f"Page {d.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# ------------------------------------------------------------------ Excel
def _xlsx(m: Dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.formatting.rule import ColorScaleRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head = PatternFill("solid", fgColor=BRAND["navy"])
    hf = Font(color="FFFFFF", bold=True)

    def sheet(ws, headers, rows, widths):
        ws.append(headers)
        for c in ws[1]:
            c.fill, c.font, c.alignment = head, hf, Alignment(vertical="center", wrap_text=True)
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"
        if rows:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=True)

    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = m["title"]
    ws["A1"].font = Font(size=16, bold=True, color=BRAND["navy"])
    ws["A2"] = f"{m['subtitle']} · {m['scope']}"
    ws["A2"].font = Font(color=BRAND["muted"])
    for i, (k, v, c) in enumerate(m["kpis"]):
        cell = ws.cell(row=4, column=1 + i, value=k)
        cell.font = Font(color=BRAND["muted"], size=9)
        val = ws.cell(row=5, column=1 + i, value=v)
        val.font = Font(size=20, bold=True, color=c)
        ws.column_dimensions[get_column_letter(1 + i)].width = 22
    ws["A7"] = m["verdict"]
    ws["A7"].font = Font(bold=True, size=12, color=m["verdict_color"])
    r = 9
    for label, text in (("Planner", m["planner"]), ("Critic", m["critic"])):
        if text:
            ws.cell(row=r, column=1, value=label).font = Font(bold=True)
            ws.cell(row=r, column=2, value=text)
            r += 1
    for line in m["outlook"].get("lines", []):
        ws.cell(row=r, column=1, value="Outlook").font = Font(bold=True, color=BRAND["violet"])
        ws.cell(row=r, column=2, value=line)
        r += 1
    for f in m["findings"]:
        ws.cell(row=r, column=1, value="Finding").font = Font(bold=True, color=BRAND["bad"])
        ws.cell(row=r, column=2, value=f)
        r += 1
    for x in m["issues"]:
        ws.cell(row=r, column=1, value="Did not finish").font = Font(bold=True, color=BRAND["warn"])
        ws.cell(row=r, column=2, value=x)
        r += 1
    if m["forecast_note"]:
        ws.cell(row=r, column=1, value="Forecast").font = Font(bold=True, color=BRAND["violet"])
        ws.cell(row=r, column=2, value=m["forecast_note"])
        r += 1

    t = wb.create_sheet("Tests")
    rows = []
    for e in m["entries"]:
        v = m["verdicts"].get(e.get("id")) or {}
        c = _case(m, e)
        ab = c["about"]
        rows.append([e.get("id"), e.get("title"), ab["kind"], e.get("severity"), STATUS.get(e.get("status"), STATUS["unknown"])[0],
                     e.get("expected"), e.get("error") or e.get("observed"), ab["checks"], ab["matters"], ab["read"], "; ".join(c["covers"]),
                     v.get("verdict"), v.get("reason"), e.get("sql"), c["original"] or "", "; ".join(c["fixes"]),
                     "\n".join("; ".join(f"{h}={x}" for h, x in zip(c["columns"], r)) for r in c["rows"])])
    sheet(t, ["ID", "Test", "Kind", "Severity", "Result", "Expected", "Observed", "What it checks", "Why it matters", "How to read the result", "Covers",
              "Critic", "Critic reason", "SQL that ran", "Claude wrote", "SQL Validator corrections", "Sample rows"], rows,
          [8, 40, 16, 10, 14, 12, 40, 50, 50, 45, 30, 9, 40, 70, 50, 40, 60])
    for row in t.iter_rows(min_row=2):
        col = {"Passed": BRAND["ok"], "Failed": BRAND["bad"], "Could not run": BRAND["warn"]}.get(row[4].value)
        if col:
            row[4].fill = PatternFill("solid", fgColor=col)
            row[4].font = Font(color="FFFFFF", bold=True)
        vc = VERDICT.get(row[11].value or "")
        if vc:
            row[11].font = Font(color=vc, bold=True)

    # every sample row, one block per test, all columns
    smp = wb.create_sheet("Sample rows")
    rr = 1
    for e in m["entries"]:
        c = _case(m, e)
        if not c["rows"]:
            continue
        smp.cell(row=rr, column=1, value=f"{e.get('id')} · {e.get('title')} ({STATUS.get(e.get('status'), STATUS['unknown'])[0]})").font = Font(bold=True, color=BRAND["navy"])
        rr += 1
        for j, h in enumerate(c["columns"], 1):
            hc = smp.cell(row=rr, column=j, value=h)
            hc.fill, hc.font = head, hf
        for r_ in c["rows"]:
            rr += 1
            for j, x in enumerate(r_, 1):
                smp.cell(row=rr, column=j, value=x)
        rr += 2
    for j in range(1, 40):
        smp.column_dimensions[get_column_letter(j)].width = 18

    if m["areas"]:
        cv = wb.create_sheet("Coverage", 1)
        st = {e.get("id"): STATUS.get(e.get("status"), STATUS["unknown"])[0] for e in m["entries"]}
        sheet(cv, ["Area", "ID", "Kind", "Required", "Columns", "Why", "Tests that cover it", "Status"],
              [[a.get("title"), a.get("id"), a.get("category"), "yes" if a.get("required") else "no", ", ".join(a.get("columns") or []), a.get("why"),
                ", ".join(f"{i} ({st.get(i, '?')})" for i in a.get("covered_by") or []),
                "covered" if a.get("covered_by") else ("NOT TESTED" if a.get("required") else "not tested (optional)")] for a in m["areas"]],
              [40, 6, 14, 9, 50, 50, 30, 18])
        for row in cv.iter_rows(min_row=2):
            row[7].font = Font(bold=True, color=BRAND["ok"] if row[7].value == "covered" else BRAND["bad"] if row[7].value == "NOT TESTED" else BRAND["muted"])

    if m["validation"]:
        d = wb.create_sheet("SQL Validator")
        sheet(d, ["Test", "Status", "Corrections", "Issues", "Invented names", "Original SQL", "SQL that ran"],
              [[x.get("id"), VALIDATOR.get(x.get("status"), VALIDATOR["ok"])[0], "\n".join(x.get("fixes") or []), "\n".join(x.get("issues") or []),
                ", ".join(x.get("hallucinated") or []), x.get("original"), x.get("sql")] for x in m["validation"]], [8, 12, 45, 45, 18, 60, 60])

    vol = m["vol"]
    if vol.get("ok"):
        f = wb.create_sheet("Forecast")
        hist = [[h["day"], h["value"], h["fitted"], None, None, None, "unusual" if h["anomaly"] else ""] for h in vol["history"]]
        fut = [[p["day"], None, None, p["yhat"], p["lo80"], p["hi80"], ""] for p in vol["forecast"]]
        sheet(f, ["Day", "Rows loaded", "Model", "Forecast", "Low (80%)", "High (80%)", "Flag"], hist + fut, [12, 14, 14, 14, 14, 14, 10])
        for row in f.iter_rows(min_row=2):
            if row[6].value == "unusual":
                for c in row[:2]:
                    c.font = Font(color=BRAND["bad"], bold=True)
        ch = LineChart()
        ch.title = f"Rows loaded and {vol['horizon']}-day forecast ({vol['model']})"
        ch.height, ch.width = 9, 26
        n = len(hist) + len(fut) + 1
        ch.add_data(Reference(f, min_col=2, max_col=6, min_row=1, max_row=n), titles_from_data=True)
        ch.set_categories(Reference(f, min_col=1, min_row=2, max_row=n))
        for s, color in zip(ch.series, [BRAND["blue"], BRAND["violet"], "A855F7", "7DD3FC", "7DD3FC"]):
            s.graphicalProperties.line.solidFill = color
            s.smooth = False
        f.add_chart(ch, "I2")

    if m["drift"]:
        dr = wb.create_sheet("Column drift")
        sheet(dr, ["Column", "Measure", "Now % (7-day median)", "Median %", "Trend pts/day", "Projected % in 14 days", "Threshold %", "Days to cross", "Risk"],
              [[x["column"], x["metric"], x["current_pct"], x["median_pct"], x["slope_pct_per_day"], x["projected_pct"], x["threshold_pct"], x["days_to_threshold"], x["risk"]] for x in m["drift"]],
              [24, 10, 14, 12, 14, 16, 12, 12, 10])
        last = len(m["drift"]) + 1
        dr.conditional_formatting.add(f"E2:E{last}", ColorScaleRule(start_type="min", start_color="D1FAE5", mid_type="num", mid_value=0, mid_color="FFFFFF", end_type="max", end_color="FECACA"))
        for row in dr.iter_rows(min_row=2):
            row[8].font = Font(bold=True, color={"high": BRAND["bad"], "medium": BRAND["warn"], "low": BRAND["ok"]}.get(row[8].value, BRAND["ink"]))
        bc = BarChart()
        bc.type = "bar"
        bc.title = "Current share by column (%)"
        bc.height, bc.width = 9, 18
        bc.add_data(Reference(dr, min_col=3, min_row=1, max_row=min(last, 16)), titles_from_data=True)
        bc.set_categories(Reference(dr, min_col=1, min_row=2, max_row=min(last, 16)))
        bc.series[0].graphicalProperties.solidFill = BRAND["violet"]
        dr.add_chart(bc, "K2")

    tl = wb.create_sheet("Timeline")
    sheet(tl, ["From", "To", "Message"], [[_name(e.get("from")), _name(e.get("to")) if e.get("to") else "", e.get("text")] for e in m["events"]], [14, 14, 110])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ PowerPoint
def _pptx(m: Dict[str, Any]) -> bytes:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu, Inches, Pt

    R = lambda h: RGBColor.from_string(h)                                          # noqa: E731
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    def text(slide, x, y, w, h, s, size=14, color=BRAND["ink"], bold=False):
        tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        lines = s if isinstance(s, list) else [s]
        for i, line in enumerate(lines):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            para.text = str(line)
            para.font.size, para.font.bold, para.font.color.rgb = Pt(size), bold, R(color)
        return tb

    def band(slide, title):
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(1.0))
        bar.fill.solid()
        bar.fill.fore_color.rgb = R(BRAND["navy"])
        bar.line.fill.background()
        acc = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(1.0), prs.slide_width, Inches(.06))
        acc.fill.solid()
        acc.fill.fore_color.rgb = R(BRAND["cyan"])
        acc.line.fill.background()
        text(slide, .5, .22, 12, .6, title, 26, "FFFFFF", True)

    # title
    s = prs.slides.add_slide(blank)
    bg = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
    bg.fill.gradient()
    bg.fill.gradient_angle = 30
    bg.fill.gradient_stops[0].color.rgb = R(BRAND["navy"])
    bg.fill.gradient_stops[1].color.rgb = R("2B1A6B")
    bg.line.fill.background()
    text(s, .8, 2.2, 11.5, 1.2, m["title"], 36, "FFFFFF", True)
    text(s, .8, 3.5, 11.5, .6, f"{m['subtitle']} · {m['scope']}", 16, "BAE6FD")
    pill = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(.8), Inches(4.4), Inches(4.2), Inches(.6))
    pill.fill.solid()
    pill.fill.fore_color.rgb = R("FFFFFF")
    pill.line.fill.background()
    pill.text_frame.text = m["verdict"]
    pill.text_frame.paragraphs[0].font.size, pill.text_frame.paragraphs[0].font.bold = Pt(16), True
    pill.text_frame.paragraphs[0].font.color.rgb = R(m["verdict_color"])

    # KPIs + conclusion
    s = prs.slides.add_slide(blank)
    band(s, "At a glance")
    for i, (k, v, c) in enumerate(m["kpis"]):
        box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(.5 + i * 2.5), Inches(1.4), Inches(2.3), Inches(1.5))
        box.fill.solid()
        box.fill.fore_color.rgb = R("F8FAFC")
        box.line.color.rgb = R(c)
        box.line.width = Pt(2)
        text(s, .65 + i * 2.5, 1.45, 2.0, .7, str(v), 36, c, True)
        text(s, .65 + i * 2.5, 2.3, 2.0, .5, k, 15, BRAND["muted"])
    lines = ([f"Planner: {m['planner']}"] if m["planner"] else []) + ([f"Critic: {m['critic']}"] if m["critic"] else []) + [f"• {f}" for f in m["findings"][:5]] \
        + [f"Did not finish: {x}" for x in m["issues"][:2]]
    text(s, .5, 3.3, 12.3, 3.8, lines or ["No conclusions recorded."], 18)

    # outcomes chart + table
    s = prs.slides.add_slide(blank)
    band(s, "Test outcomes")
    cd = CategoryChartData()
    cd.categories = ["Passed", "Failed", "Could not run"]
    cd.add_series("Tests", (m["n"]["pass"], m["n"]["fail"], m["n"]["error"]))
    gf = s.shapes.add_chart(XL_CHART_TYPE.DOUGHNUT, Inches(.4), Inches(1.3), Inches(4.2), Inches(4.2), cd)
    ch = gf.chart
    ch.has_legend, ch.legend.position, ch.legend.include_in_layout = True, XL_LEGEND_POSITION.BOTTOM, False
    for pt, col in zip(ch.plots[0].series[0].points, [BRAND["ok"], BRAND["bad"], BRAND["warn"]]):
        pt.format.fill.solid()
        pt.format.fill.fore_color.rgb = R(col)
    rows = m["entries"][:12]
    tbl = s.shapes.add_table(len(rows) + 1, 4, Inches(4.9), Inches(1.3), Inches(8.0), Inches(.35 * (len(rows) + 1))).table
    for j, (hd, w) in enumerate(zip(["Result", "Test", "Severity", "Critic"], [1.4, 4.2, 1.1, 1.3])):
        tbl.columns[j].width = Inches(w)
        c = tbl.cell(0, j)
        c.text = hd
        c.fill.solid()
        c.fill.fore_color.rgb = R(BRAND["navy"])
        c.text_frame.paragraphs[0].font.color.rgb, c.text_frame.paragraphs[0].font.size, c.text_frame.paragraphs[0].font.bold = R("FFFFFF"), Pt(11), True
    for i, e in enumerate(rows, 1):
        lab, col = STATUS.get(e.get("status"), STATUS["unknown"])
        v = (m["verdicts"].get(e.get("id")) or {}).get("verdict", "-")
        for j, val in enumerate([lab, e.get("title", ""), e.get("severity", ""), v]):
            c = tbl.cell(i, j)
            c.text = str(val)
            para = c.text_frame.paragraphs[0]
            para.font.size = Pt(10)
            c.fill.solid()
            c.fill.fore_color.rgb = R("FFFFFF" if i % 2 else "F1F5F9")
            if j == 0:
                para.font.color.rgb, para.font.bold = R(col), True
            if j == 3 and v in VERDICT:
                para.font.color.rgb, para.font.bold = R(VERDICT[v]), True

    # coverage
    if m["areas"]:
        s = prs.slides.add_slide(blank)
        band(s, f"Coverage: {sum(1 for a in m['areas'] if a.get('covered_by'))} of {len(m['areas'])} areas tested")
        st = {e.get("id"): e.get("status") for e in m["entries"]}
        rows_ = m["areas"][:14]
        tb = s.shapes.add_table(len(rows_) + 1, 3, Inches(.4), Inches(1.3), Inches(12.5), Inches(.36 * (len(rows_) + 1))).table
        for j, (hd, w) in enumerate(zip(["Area", "Columns", "Tests"], [4.8, 5.2, 2.5])):
            tb.columns[j].width = Inches(w)
            c = tb.cell(0, j)
            c.text = hd
            c.fill.solid()
            c.fill.fore_color.rgb = R(BRAND["blue"])
            c.text_frame.paragraphs[0].font.color.rgb, c.text_frame.paragraphs[0].font.size, c.text_frame.paragraphs[0].font.bold = R("FFFFFF"), Pt(11), True
        for i, a in enumerate(rows_, 1):
            ids = a.get("covered_by") or []
            cols_ = ", ".join(a.get("columns") or [])
            vals = [a.get("title", ""), cols_[:110] + ("…" if len(cols_) > 110 else ""), ", ".join(ids) or ("not tested" if a.get("required") else "optional, not tested")]
            for j, val in enumerate(vals):
                c = tb.cell(i, j)
                c.text = str(val)
                para = c.text_frame.paragraphs[0]
                para.font.size = Pt(9.5)
                c.fill.solid()
                c.fill.fore_color.rgb = R("FFFFFF" if i % 2 else "F1F5F9")
                if j == 2:
                    bad = not ids and a.get("required")
                    worst = "fail" if any(st.get(x) == "fail" for x in ids) else "pass"
                    para.font.bold = True
                    para.font.color.rgb = R(BRAND["bad"] if bad or (ids and worst == "fail") else BRAND["ok"] if ids else BRAND["muted"])

    # forecast
    vol = m["vol"]
    s = prs.slides.add_slide(blank)
    band(s, "Forecast and outlook")
    if m["outlook"]:
        text(s, .5, 1.25, 2.2, 1.0, str(m["outlook"].get("score", "")), 48, BRAND["violet"], True)
        text(s, 2.6, 1.3, 10.3, 1.4, [str(m["outlook"].get("band", "")).title()] + m["outlook"].get("lines", [])[:3], 14)
    else:
        text(s, .5, 1.4, 12.3, 1.2, m["forecast_note"], 18, BRAND["muted"])
    if vol.get("ok"):
        cd = CategoryChartData()
        hist = vol["history"][-45:]
        cats = [h["day"][5:] for h in hist] + [p["day"][5:] for p in vol["forecast"]]
        cd.categories = cats
        cd.add_series("Rows loaded", [h["value"] for h in hist] + [None] * len(vol["forecast"]))
        cd.add_series("Forecast", [None] * (len(hist) - 1) + [hist[-1]["value"]] + [p["yhat"] for p in vol["forecast"]])
        cd.add_series("High (80%)", [None] * len(hist) + [p["hi80"] for p in vol["forecast"]])
        cd.add_series("Low (80%)", [None] * len(hist) + [p["lo80"] for p in vol["forecast"]])
        gf = s.shapes.add_chart(XL_CHART_TYPE.LINE, Inches(.4), Inches(2.8), Inches(12.5), Inches(4.4), cd)
        ch = gf.chart
        ch.has_legend, ch.legend.position, ch.legend.include_in_layout = True, XL_LEGEND_POSITION.TOP, False
        for ser, col, wpt in zip(ch.plots[0].series, [BRAND["blue"], BRAND["violet"], "7DD3FC", "7DD3FC"], [2.25, 2.75, 1.25, 1.25]):
            ser.format.line.color.rgb = R(col)
            ser.format.line.width = Pt(wpt)
            ser.smooth = False
        ch.category_axis.tick_labels.font.size = Pt(8)
        ch.value_axis.tick_labels.font.size = Pt(9)

    # drift
    if m["drift"]:
        s = prs.slides.add_slide(blank)
        band(s, "Column drift: where data quality is heading")
        top = m["drift"][:10]
        cd = CategoryChartData()
        cd.categories = [f"{d['column']} {d['metric']}" for d in top]
        cd.add_series("Now %", [d["current_pct"] for d in top])
        cd.add_series("In 14 days %", [d["projected_pct"] for d in top])
        gf = s.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(.4), Inches(1.3), Inches(8.2), Inches(5.8), cd)
        ch = gf.chart
        ch.has_legend, ch.legend.position, ch.legend.include_in_layout = True, XL_LEGEND_POSITION.TOP, False
        for ser, col in zip(ch.plots[0].series, [BRAND["blue"], BRAND["violet"]]):
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = R(col)
        notes = [f"{d['column']} {d['metric']}: {d['risk']} risk, {d['slope_pct_per_day']:+.3f} pts/day" + (f", crosses {d['threshold_pct']}% in ~{d['days_to_threshold']} d" if d["days_to_threshold"] else "") for d in top[:8]]
        text(s, 8.8, 1.4, 4.2, 5.6, notes, 13)

    # test cases: 3 per slide, SQL + result
    ents = m["entries"]
    for k in range(0, len(ents), 3):
        s = prs.slides.add_slide(blank)
        band(s, f"Test cases ({k + 1}-{min(k + 3, len(ents))} of {len(ents)})")
        for j, e in enumerate(ents[k:k + 3]):
            c = _case(m, e)
            top = 1.3 + j * 2.0
            badge = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(.4), Inches(top), Inches(1.6), Inches(.5))
            badge.fill.solid()
            badge.fill.fore_color.rgb = R(c["color"])
            badge.line.fill.background()
            badge.text_frame.text = c["label"]
            bp = badge.text_frame.paragraphs[0]
            bp.font.size, bp.font.bold, bp.font.color.rgb = Pt(13), True, R("FFFFFF")
            text(s, 2.15, top - .05, 10.8, .4, f"{e.get('id')} · {e.get('title')}", 15, BRAND["ink"], True)
            obs = str(e.get('error') or e.get('observed') or '-')
            text(s, 2.15, top + .3, 10.8, .3, f"{c['about']['kind']}  ·  Expected {e.get('expected') or '-'}  ·  Observed {obs[:120]}{'…' if len(obs) > 120 else ''}" + (f"  ·  Critic: {c['verdict'].get('verdict')}" if c["verdict"] else ""), 11, BRAND["muted"])
            chk = c["about"]["checks"]
            text(s, 2.15, top + .58, 10.8, .3, chk[:170] + ("…" if len(chk) > 170 else ""), 10, BRAND["ink"])
            box = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(.4), Inches(top + .92), Inches(12.5), Inches(.98))
            box.fill.solid()
            box.fill.fore_color.rgb = R("F1F5F9")
            box.line.fill.background()
            tf = box.text_frame
            tf.word_wrap = True
            sq = re.sub(r"\s+", " ", str(e.get("sql") or ""))
            tf.text = sq[:360] + (" … (full SQL in the Excel and HTML reports)" if len(sq) > 360 else "")
            tp = tf.paragraphs[0]
            tp.font.size, tp.font.name, tp.font.color.rgb = Pt(9.5), "Consolas", R(BRAND["ink"])

    # validator + next steps
    s = prs.slides.add_slide(blank)
    band(s, "SQL Validator and next steps")
    fixed = [d for d in m["validation"] if d.get("status") in ("corrected", "repair", "blocked")]
    text(s, .5, 1.3, 6.2, 5.8, [f"{d.get('id')}: {VALIDATOR.get(d.get('status'), VALIDATOR['ok'])[0]} - " + "; ".join((d.get("fixes") or []) + (d.get("issues") or []))[:180] for d in fixed[:10]] or ["Every statement was clean."], 15)
    text(s, 7.0, 1.3, 5.9, 5.8, ["Still missing:"] + [f"• {x}" for x in m["missing"][:8]] or ["Nothing missing."], 16)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


MEDIA = {"html": "text/html; charset=utf-8", "pdf": "application/pdf",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def build(run: Dict[str, Any], fmt: str) -> Tuple[bytes, str, str]:
    m = _model(run)
    o = run.get("opts") or {}
    stem = re.sub(r"[^A-Za-z0-9_]+", "_", f"verity_{o.get('schema', '')}_{o.get('table', '')}").strip("_").lower()
    body = {"html": _html, "pdf": _pdf, "xlsx": _xlsx, "pptx": _pptx}[fmt](m)
    return body, MEDIA[fmt], f"{stem}.{fmt}"
