# eh-excel-export-all-metrics-v1
"""
eh-excel-export-all-metrics-v1: Excel report generation for Load Trending.

Sheets:
  1. Summary       — Cox-branded header, meta, 5 stat tiles
  2. Daily Trend   — data table + native Excel line chart
  3. Per-column data (LONG FORMAT, ALL METRICS)
                   — one row per (column, day) with row-cnt + null/neg/zero counts + % each
                     green->red tinting on all three % columns
                     "-" for VARCHAR neg/zero (check doesn't apply)
                     Excel AutoFilter enabled
  4. AI Insights   — one observation per row

Key names from build_per_column_trend:
  row['__rows']              total rows for this bucket/day
  row['{COL}_notnull']       non-null count
  row['{COL}_nulls']         null count
  row['{COL}_negs']          negative count (numeric only)
  row['{COL}_zeros']         zero count (numeric only)
  row['{COL}_distinct']      distinct count (opt-in only)

Percentages computed here as: count / __rows * 100
"""
from __future__ import annotations

import io
import re
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import (
    Alignment, Border, Font, PatternFill, Side,
)
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

log = logging.getLogger("cox_eh.load_trending_export")

# ---------- Cox brand palette (approximate) -------------------------------
COX_ORANGE = "F26522"
COX_INK = "1E2A38"
GREY_LIGHT = "F5F7FA"
GREY_MID = "6B7280"
STAT_GREEN = "10B981"
STAT_AMBER = "F59E0B"
STAT_RED = "EF4444"


def _thin_border() -> Border:
    s = Side(border_style="thin", color="D1D5DB")
    return Border(left=s, right=s, top=s, bottom=s)


def _header_fill() -> PatternFill:
    return PatternFill("solid", fgColor=COX_ORANGE)


def _header_font(size: int = 11) -> Font:
    return Font(name="Calibri", size=size, bold=True, color="FFFFFF")


def _tint_for_pct(value: float) -> str:
    """Green (0%) -> Yellow (50%) -> Red (100%) tint. Softened for readable text."""
    v = max(0.0, min(100.0, float(value))) / 100.0
    if v <= 0.5:
        t = v / 0.5
        r = int(16 + (234 - 16) * t)
        g = int(185 + (179 - 185) * t)
        b = int(129 + (8 - 129) * t)
    else:
        t = (v - 0.5) / 0.5
        r = int(234 + (239 - 234) * t)
        g = int(179 + (68 - 179) * t)
        b = int(8 + (68 - 8) * t)
    def soften(c: int) -> int:
        return int(c + (255 - c) * 0.65)
    return f"{soften(r):02X}{soften(g):02X}{soften(b):02X}"


def _sanitize_filename_part(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", (s or "unknown"))[:60]


def build_workbook(payload: Dict[str, Any]) -> bytes:
    wb = Workbook()
    _build_summary_sheet(wb, payload)
    _build_trend_sheet(wb, payload)
    if payload.get("col_series"):
        _build_column_summary_sheet(wb, payload)
        _build_percolumn_sheet(wb, payload)
    _build_insights_sheet(wb, payload)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# =============================================================================
# Sheet 1 — Summary
# =============================================================================

def _build_summary_sheet(wb: Workbook, payload: Dict[str, Any]) -> None:
    ws = wb.active
    ws.title = "Summary"

    ws.merge_cells("A1:F2")
    cell = ws["A1"]
    cell.value = "Load Volume Trend Report"
    cell.fill = _header_fill()
    cell.font = Font(name="Calibri", size=18, bold=True, color="FFFFFF")
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 20
    ws.row_dimensions[2].height = 20

    ws["A3"] = "Cox Communications - AI Data Reliability Framework"
    ws["A3"].font = Font(name="Calibri", size=10, italic=True, color=GREY_MID)
    ws.merge_cells("A3:F3")

    _s = payload.get("series") or {}
    _b = _s.get("baseline") or {}
    _cols = (payload.get("columns_meta") or [])
    meta_rows = [
        ("Environment",   payload.get("env") or "-"),
        ("Connection",    payload.get("connection") or "-"),
        ("Schema",        payload.get("schema") or "-"),
        ("Table",         payload.get("table") or "-"),
        ("Date Column",   payload.get("date_column") or "-"),
        ("Mode",          payload.get("mode") or "daily"),
        ("Window",        f"{_s.get('window_start') or '-'} to {_s.get('window_end') or '-'}"),
        ("Baseline",      (f"{_b.get('window_size')} periods, {_b.get('from_day')} to {_b.get('to_day')}"
                           f" ({'all earlier periods' if (_b.get('setting') or 'auto') == 'auto' else 'last ' + str(_b.get('setting'))});"
                           f" {_b.get('excluded_count', 0)} set aside as not normal")
                          if _b.get("window_size") is not None else "off"),
        ("Normal range",  (f"{int(_b.get('lower_bound') or 0):,} to {int(_b.get('upper_bound') or 0):,} rows"
                           f" (expected {int(_b.get('expected') or 0):,}, ± 2 std dev)") if _b.get("window_size") is not None else "-"),
        ("Columns profiled", f"{len(_cols)} (see 'Per-column summary' and 'Per-column data')" if _cols else "none"),
        ("Generated",     datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")),
    ]
    row_start = 5
    for i, (label, value) in enumerate(meta_rows):
        r = row_start + i
        ws.cell(row=r, column=1, value=label).font = Font(bold=True, size=10)
        ws.cell(row=r, column=2, value=str(value)).font = Font(size=10)
        ws.cell(row=r, column=1).fill = PatternFill("solid", fgColor=GREY_LIGHT)

    series = payload.get("series") or {}
    stats = series.get("stats") or {}
    current_load = series.get("current_load") or {}
    baseline = series.get("baseline") or {}

    current_val = current_load.get("count") or (
        (series.get("series") or [{}])[-1].get("count") if series.get("series") else 0
    )
    expected_val = int(baseline.get("expected") or stats.get("avg") or 0)
    dev_pct = current_load.get("deviation_pct")
    trend_dir = (baseline.get("trend_direction") or "").upper()
    trend_pct = baseline.get("trend_pct")
    anomalies = (stats.get("spike_days") or 0) + (stats.get("drop_days") or 0)

    tile_row = row_start + len(meta_rows) + 2
    ws.cell(row=tile_row, column=1, value="Key Metrics").font = Font(bold=True, size=12, color=COX_INK)

    tiles = [
        ("Current load",  f"{int(current_val):,}", None),
        ("Expected",      f"{expected_val:,}",     None),
        ("Deviation",     (f"{'+' if (dev_pct or 0) >= 0 else ''}{dev_pct:.1f}%" if dev_pct is not None else "-"),
         (STAT_RED if current_load.get("status") == "critical" else
          STAT_AMBER if current_load.get("status") == "warning" else None)),
        ("Trend",         (f"{trend_dir} {'+' if (trend_pct or 0) >= 0 else ''}{trend_pct:.1f}%" if trend_pct is not None else "-"),
         (STAT_AMBER if trend_dir == "DECREASING" else None)),
        ("Anomalies",     str(anomalies),
         (STAT_RED if anomalies > 3 else STAT_AMBER if anomalies > 0 else None)),
    ]

    tile_data_row = tile_row + 1
    tile_value_row = tile_row + 2
    for i, (label, value, highlight) in enumerate(tiles):
        col = 1 + i
        lc = ws.cell(row=tile_data_row, column=col, value=label)
        lc.font = Font(bold=True, size=9, color=GREY_MID)
        lc.alignment = Alignment(horizontal="center")
        lc.fill = PatternFill("solid", fgColor=GREY_LIGHT)
        lc.border = _thin_border()
        vc = ws.cell(row=tile_value_row, column=col, value=value)
        vc.font = Font(bold=True, size=14, color=(highlight or COX_INK))
        vc.alignment = Alignment(horizontal="center", vertical="center")
        vc.border = _thin_border()

    ws.row_dimensions[tile_value_row].height = 30

    ws.column_dimensions["A"].width = 18
    for c in ("B", "C", "D", "E", "F"):
        ws.column_dimensions[c].width = 18


# =============================================================================
# Sheet 2 — Daily Trend
# =============================================================================

def _build_trend_sheet(wb: Workbook, payload: Dict[str, Any]) -> None:
    ws = wb.create_sheet("Daily Trend")

    series = payload.get("series") or {}
    rows = series.get("series") or []
    stats = series.get("stats") or {}
    baseline = series.get("baseline") or {}

    headers = ["Day", "Count", "Is Spike", "Is Drop", "Status"]
    for j, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=j, value=h)
        cell.font = _header_font(10)
        cell.fill = _header_fill()
        cell.alignment = Alignment(horizontal="center")
        cell.border = _thin_border()

    spike_thresh = stats.get("spike_threshold")
    drop_thresh = stats.get("drop_threshold")

    for i, row in enumerate(rows, start=2):
        count = row.get("count") or 0
        is_spike = spike_thresh is not None and count >= spike_thresh
        is_drop = drop_thresh is not None and drop_thresh > 0 and count <= drop_thresh
        status = row.get("status") or ""
        vals = [row.get("day"), count, "Y" if is_spike else "", "Y" if is_drop else "", status]
        for j, val in enumerate(vals, start=1):
            c = ws.cell(row=i, column=j, value=val)
            c.font = Font(size=10)
            c.border = _thin_border()
            if j == 2:
                c.number_format = "#,##0"
                c.alignment = Alignment(horizontal="right")
            elif j in (3, 4):
                c.alignment = Alignment(horizontal="center")
                if val == "Y":
                    c.fill = PatternFill("solid", fgColor="FEE2E2" if j == 3 else "FEF3C7")

    n = len(rows)
    if n == 0:
        return

    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 15
    for c in ("C", "D", "E"):
        ws.column_dimensions[c].width = 10

    chart = LineChart()
    chart.title = "Daily Load Volume"
    chart.style = 12
    chart.y_axis.title = "Row Count"
    chart.x_axis.title = "Day"
    chart.height = 10
    chart.width = 20

    data_ref = Reference(ws, min_col=2, min_row=1, max_col=2, max_row=n + 1)
    cats_ref = Reference(ws, min_col=1, min_row=2, max_row=n + 1)
    chart.add_data(data_ref, titles_from_data=True)
    chart.set_categories(cats_ref)
    ws.add_chart(chart, "G2")

    note_row = n + 3
    ws.cell(row=note_row, column=1,
            value=(f"Baseline expected band: "
                   f"{int(baseline.get('lower_bound') or 0):,} - {int(baseline.get('upper_bound') or 0):,}"
                   f" | spike threshold: {int(spike_thresh or 0):,}"
                   f" | drop threshold: {int(drop_thresh or 0):,}"
                   ))
    ws.cell(row=note_row, column=1).font = Font(italic=True, size=9, color=GREY_MID)
    ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=6)


# =============================================================================
# Sheet 3 — Per-column data (LONG FORMAT, ALL METRICS)
# =============================================================================

def _build_column_summary_sheet(wb: Workbook, payload: Dict[str, Any]) -> None:
    """One row per column: latest / average / highest null, negative and zero
    share over the window, plus the latest counts."""
    series_rows = (payload.get("col_series") or {}).get("series") or []
    columns_meta = payload.get("columns_meta") or []
    if not series_rows or not columns_meta:
        return
    ws = wb.create_sheet("Per-column summary")
    headers = ["Column", "Type", "Latest day", "Rows",
               "Nulls", "Null % latest", "Null % avg", "Null % max",
               "Negatives", "Neg % latest", "Neg % avg", "Neg % max",
               "Zeros", "Zero % latest", "Zero % avg", "Zero % max"]
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=j, value=h)
        c.font = _header_font(10); c.fill = _header_fill(); c.border = _thin_border()
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    ws.row_dimensions[1].height = 30
    loaded = [r for r in series_rows if r.get("__rows")]
    last = loaded[-1] if loaded else series_rows[-1]
    thin = _thin_border()
    for i, cm in enumerate(columns_meta, start=2):
        name = cm.get("column_name") or cm.get("name") or ""
        vals = [name, cm.get("data_type") or cm.get("kind") or "", last.get("day"), last.get("__rows")]
        for metric, ok in (("nulls", True), ("negs", bool(cm.get("supports_neg"))), ("zeros", bool(cm.get("supports_zero")))):
            if not ok:
                vals += [None, None, None, None]
                continue
            pcts = [round(float(r.get(f"{name}_{metric}") or 0) / float(r["__rows"]) * 100.0, 2)
                    for r in loaded if r.get(f"{name}_{metric}") is not None]
            latest_cnt = last.get(f"{name}_{metric}")
            latest_pct = (round(float(latest_cnt) / float(last["__rows"]) * 100.0, 2)
                          if latest_cnt is not None and last.get("__rows") else None)
            vals += [latest_cnt, latest_pct,
                     round(sum(pcts) / len(pcts), 2) if pcts else None,
                     max(pcts) if pcts else None]
        for j, v in enumerate(vals, start=1):
            c = ws.cell(row=i, column=j)
            c.border = thin
            if v is None:
                c.value = "-"; c.alignment = Alignment(horizontal="center"); c.font = Font(color="BBBBBB", size=10)
            elif j in (1,):
                c.value = v; c.font = Font(name="Consolas", size=10, bold=True)
            elif j in (2, 3):
                c.value = v; c.font = Font(size=10); c.alignment = Alignment(horizontal="center")
            elif headers[j - 1] in ("Rows", "Nulls", "Negatives", "Zeros"):
                c.value = int(v); c.number_format = "#,##0"; c.font = Font(name="Consolas", size=10)
            else:
                c.value = float(v); c.number_format = '0.00"%"'; c.font = Font(name="Consolas", size=10)
                c.fill = PatternFill("solid", fgColor=_tint_for_pct(float(v)))
    widths = [28, 12, 12, 12] + [11, 10, 10, 10] * 3
    for j, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(columns_meta) + 1}"


def _build_percolumn_sheet(wb: Workbook, payload: Dict[str, Any]) -> None:
    col_series = payload.get("col_series") or {}
    series_rows = col_series.get("series") or []
    columns_meta = payload.get("columns_meta") or []

    if not series_rows or not columns_meta:
        return

    ws = wb.create_sheet("Per-column data")

    # Headers
    headers = [
        "Column", "Day", "Row Cnt",
        "Null Cnt", "Null %",
        "Neg Cnt",  "Neg %",
        "Zero Cnt", "Zero %",
    ]
    for j, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=j, value=h)
        cell.font = _header_font(10)
        cell.fill = _header_fill()
        cell.alignment = Alignment(horizontal="center")
        cell.border = _thin_border()

    # Build rows: (column, day) tuples with all metrics
    dash_font = Font(color="BBBBBB", size=10)
    normal_font = Font(name="Consolas", size=10)
    thin = _thin_border()

    output_row = 2
    for col_meta in columns_meta:
        cname = col_meta.get("column_name") or col_meta.get("name") or ""
        supports_neg = bool(col_meta.get("supports_neg"))
        supports_zero = bool(col_meta.get("supports_zero"))

        for sr in series_rows:
            day = sr.get("day")
            total = sr.get("__rows")
            null_cnt = sr.get(f"{cname}_nulls")
            neg_cnt = sr.get(f"{cname}_negs") if supports_neg else None
            zero_cnt = sr.get(f"{cname}_zeros") if supports_zero else None

            def pct(cnt):
                if cnt is None or not total:
                    return None
                try:
                    v = (float(cnt) / float(total)) * 100.0
                    # a handful of bad rows in millions must not print as 0%
                    return round(v, 2) if v == 0 or v >= 0.1 else round(v, 4) or round(v, 6)
                except (TypeError, ValueError, ZeroDivisionError):
                    return None

            null_pct = pct(null_cnt)
            neg_pct = pct(neg_cnt) if supports_neg else None
            zero_pct = pct(zero_cnt) if supports_zero else None

            # Row values
            values = [
                (cname, "text-left"),
                (day, "text-center"),
                (total, "count"),
                (null_cnt, "count"),
                (null_pct, "pct"),
                (neg_cnt if supports_neg else None, "count-optional"),
                (neg_pct if supports_neg else None, "pct-optional"),
                (zero_cnt if supports_zero else None, "count-optional"),
                (zero_pct if supports_zero else None, "pct-optional"),
            ]

            for j, (v, kind) in enumerate(values, start=1):
                c = ws.cell(row=output_row, column=j)
                c.border = thin

                if v is None or (kind.endswith("-optional") and v is None):
                    c.value = "-"
                    c.alignment = Alignment(horizontal="center")
                    c.font = dash_font
                elif kind == "text-left":
                    c.value = v
                    c.alignment = Alignment(horizontal="left", indent=1)
                    c.font = Font(name="Consolas", size=10, bold=True)
                elif kind == "text-center":
                    c.value = v
                    c.alignment = Alignment(horizontal="center")
                    c.font = Font(size=10)
                elif kind.startswith("count"):
                    try:
                        c.value = int(v)
                    except (TypeError, ValueError):
                        c.value = v
                    c.number_format = "#,##0"
                    c.alignment = Alignment(horizontal="right")
                    c.font = normal_font
                elif kind.startswith("pct"):
                    try:
                        c.value = float(v)
                    except (TypeError, ValueError):
                        c.value = v
                        continue
                    c.number_format = '0.0000"%"' if 0 < float(v) < 0.1 else '0.00"%"'
                    c.alignment = Alignment(horizontal="right")
                    c.font = normal_font
                    try:
                        c.fill = PatternFill("solid", fgColor=_tint_for_pct(float(v)))
                    except (TypeError, ValueError):
                        pass

            output_row += 1

    # Column widths
    widths = [28, 12, 13, 13, 10, 13, 10, 13, 10]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # Freeze first row + first two columns (Column, Day)
    ws.freeze_panes = "C2"

    # Excel AutoFilter for the whole range
    last_col = get_column_letter(len(headers))
    last_row = output_row - 1
    if last_row >= 2:
        ws.auto_filter.ref = f"A1:{last_col}{last_row}"


# =============================================================================
# Sheet 4 — AI Insights
# =============================================================================

def _build_insights_sheet(wb: Workbook, payload: Dict[str, Any]) -> None:
    ws = wb.create_sheet("AI Insights")
    insights = payload.get("ai_insights") or []

    ws.cell(row=1, column=1, value="AI Observations").font = _header_font(11)
    ws.cell(row=1, column=1).fill = _header_fill()
    ws.merge_cells("A1:D1")
    ws.row_dimensions[1].height = 22

    if not insights:
        ws.cell(row=3, column=1, value="No AI observations available for this report.").font = Font(italic=True, color=GREY_MID)
        return

    for i, obs in enumerate(insights, start=3):
        if isinstance(obs, dict):
            obs = " - ".join(x for x in (f"[{obs.get('severity')}]" if obs.get("severity") else "",
                                         obs.get("title") or "", obs.get("description") or "") if x)
        c = ws.cell(row=i, column=1, value=str(obs))
        c.font = Font(size=10)
        c.alignment = Alignment(vertical="top", wrap_text=True)
        c.border = _thin_border()
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=4)
        ws.row_dimensions[i].height = max(20, min(120, 15 * (1 + len(str(obs)) // 90)))

    ws.column_dimensions["A"].width = 30
    for col in ("B", "C", "D"):
        ws.column_dimensions[col].width = 20


def build_filename(payload: Dict[str, Any]) -> str:
    table = _sanitize_filename_part(payload.get("table") or "table")
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M")
    return f"load_trend_{table}_{ts}.xlsx"
