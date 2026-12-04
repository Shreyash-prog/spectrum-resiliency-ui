"""
Excel renderer (XlsxWriter): styled data sheets as Excel tables (filter, banding, frozen header, number formats,
data bars), NATIVE Excel charts fed from a hidden ChartData sheet (so users can restyle them in Excel), a
heatmap as a colour-scaled matrix, images for chart types Excel has no native equivalent for, a Queries sheet
with the SQL behind the numbers, and a Summary sheet with KPIs and narrative.

Used by create_file kind=xlsx and by build_report.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import filegen
from ..config import get_config
from . import common

log = logging.getLogger("daa.render.xlsx")

NATIVE = {"bar": ("column", None), "horizontal_bar": ("bar", None), "stacked_bar": ("column", "stacked"), "line": ("line", None),
          "area": ("area", None), "scatter": ("scatter", "straight_with_markers"), "pie": ("pie", None), "doughnut": ("doughnut", None),
          "radar": ("radar", "with_markers"), "mixed": ("column", None), "histogram": ("column", None), "funnel": ("bar", None),
          "candlestick": ("stock", None)}
COLORS = ["#0076BC", "#E8730C", "#2E9E5B", "#8A94A6", "#30B0C7", "#E6A100", "#A2845E", "#00A39B", "#D94444", "#5B6B82", "#6FA8DC", "#C98A4B"]     # same order as filegen.PALETTE / echarts-spec.js


# Formulas a workbook may carry: arithmetic over cells of this workbook with a short list of functions. Everything else that starts with "=" stays
# text, so a value from the database (or a crafted one) can never become a live formula: no links, no external references, no DDE, no commands.
_FORMULA_FUNCS = {"SUM", "AVERAGE", "ROUND", "ROUNDUP", "ROUNDDOWN", "IF", "IFERROR", "ABS", "MIN", "MAX", "COUNT", "COUNTA", "COUNTIF", "COUNTIFS", "SUMIF",
                  "SUMIFS", "AVERAGEIF", "STDEV", "MEDIAN", "AND", "OR", "NOT", "INT", "MOD", "SUMPRODUCT", "PERCENTILE", "TEXT", "VLOOKUP", "INDEX", "MATCH"}
_FORMULA_OK = re.compile(r"""^=(?:[A-Za-z_][A-Za-z0-9_.]*\(|'[A-Za-z0-9 _.\-]{1,31}'!|[A-Za-z_][A-Za-z0-9_]{0,30}!|\$?[A-Za-z]{1,3}\$?\d{1,7}|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|
                         "[^"|!\\]{0,60}"|\d+(?:\.\d+)?%?|TRUE|FALSE|[-+*/^&=<>(),:\s])+$""", re.X)


def safe_formula(s: str) -> bool:
    """True for a calculation that only uses cells of this workbook and the allowed functions."""
    if not isinstance(s, str) or len(s) > 400 or not s.startswith("=") or not _FORMULA_OK.match(s):
        return False
    if re.search(r"[|\[\]{}]|://|\\\\", s):                       # external workbook refs, DDE pipes, URLs, UNC paths
        return False
    return all(f.upper() in _FORMULA_FUNCS for f in re.findall(r"([A-Za-z_][A-Za-z0-9_.]*)\(", s))


class _Book:
    def __init__(self, theme: Optional[Dict[str, Any]] = None) -> None:
        import xlsxwriter
        from . import theme as _theme
        th = _theme.flat(theme) if theme else _theme.flat(None)
        heading, accent, text_c, muted = th["heading"], th["accent"], th["text"], th["muted"]
        self.theme = th
        self.buf = io.BytesIO()
        self.wb = xlsxwriter.Workbook(self.buf, {"in_memory": True, "nan_inf_to_errors": True, "remove_timezone": True})
        self.names: set = set()
        self.data_ws = None
        self.data_row = 0
        self.charts_ws = None
        self.charts_row = 1
        self.f = {
            "title": self.wb.add_format({"bold": True, "font_size": 18, "font_color": heading}),
            "sub": self.wb.add_format({"font_size": 11, "font_color": muted}),
            "h1": self.wb.add_format({"bold": True, "font_size": 13, "font_color": heading, "bottom": 2, "bottom_color": accent}),
            "h2": self.wb.add_format({"bold": True, "font_size": 11, "font_color": heading}),
            "text": self.wb.add_format({"text_wrap": True, "valign": "top", "font_color": text_c}),
            "muted": self.wb.add_format({"font_color": muted, "italic": True}),
            "hdr": self.wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": heading, "border": 1, "border_color": heading}),
            "int": self.wb.add_format({"num_format": "#,##0"}),
            "num": self.wb.add_format({"num_format": "#,##0.00"}),
            "date": self.wb.add_format({"num_format": "yyyy-mm-dd"}),
            "sql": self.wb.add_format({"font_name": "Consolas", "font_size": 9, "text_wrap": True, "valign": "top"}),
            "kpi_label": self.wb.add_format({"font_size": 9, "font_color": "#5B6B82", "bg_color": "#F4F8FC", "border": 1, "border_color": "#D7E3EF"}),
            "kpi_value": self.wb.add_format({"bold": True, "font_size": 16, "font_color": heading, "bg_color": "#F4F8FC", "border": 1, "border_color": "#D7E3EF"}),
            "kpi_good": self.wb.add_format({"font_size": 9, "font_color": "#1B7F4F", "bg_color": "#F4F8FC", "border": 1, "border_color": "#D7E3EF"}),
            "kpi_bad": self.wb.add_format({"font_size": 9, "font_color": "#B3261E", "bg_color": "#F4F8FC", "border": 1, "border_color": "#D7E3EF"}),
            "kpi_neutral": self.wb.add_format({"font_size": 9, "font_color": "#5B6B82", "bg_color": "#F4F8FC", "border": 1, "border_color": "#D7E3EF"}),
        }

    def sheet_name(self, wanted: str, fallback: str = "Sheet") -> str:
        base = re.sub(r"[\[\]:*?/\\]", "_", str(wanted or fallback)).strip() or fallback
        base = base[:28]
        name, k = base, 2
        while name.lower() in self.names:
            name = f"{base[:25]}_{k}"; k += 1
        self.names.add(name.lower())
        return name

    # ---- data sheets --------------------------------------------------------
    def table_sheet(self, name: str, table: Dict[str, Any], caption: str = "") -> str:
        ws = self.wb.add_worksheet(self.sheet_name(name))
        cols = table["columns"]
        rows = table["rows"][: get_config().settings.excel_sheet_max_rows]
        start = 0
        if caption:
            ws.write(0, 0, caption, self.f["h2"]); start = 2
        if not cols:
            ws.write(start, 0, "(no columns)", self.f["muted"]); return ws.name
        numeric = set(common.numeric_columns(table))
        is_int = {ci for ci in numeric if all(isinstance(r[ci], int) for r in rows[:200] if ci < len(r) and r[ci] is not None)}
        bold = set(table.get("bold_rows") or [])
        for ri, r in enumerate(rows):
            for ci in range(len(cols)):
                v = r[ci] if ci < len(r) else None
                self._cell(ws, start + 1 + ri, ci, v, ci in numeric, ci in is_int, ri in bold)
        last_row = start + max(1, len(rows))
        columns = [{"header": str(c) or f"col{i + 1}"} for i, c in enumerate(cols)]
        seen: set = set()
        for c in columns:   # Excel table headers must be unique
            h = c["header"]; k = 2
            while h.lower() in seen:
                h = f"{c['header']}_{k}"; k += 1
            seen.add(h.lower()); c["header"] = h
        ws.add_table(start, 0, last_row, len(cols) - 1, {"columns": columns, "style": "Table Style Medium 2", "name": _table_name(ws.name)})
        for ci, c in enumerate(cols):
            width = max([len(str(c))] + [len(common.fmt_value(r[ci])) for r in rows[:300] if ci < len(r) and r[ci] is not None] + [6])
            ws.set_column(ci, ci, min(60, width + 3))
            if ci in numeric and len(rows) > 1:
                ws.conditional_format(start + 1, ci, last_row, ci, {"type": "data_bar", "bar_color": "#BBD9F0", "bar_solid": True, "bar_no_border": True})
        ws.freeze_panes(start + 1, 0)
        if table.get("truncated"):
            ws.write(last_row + 2, 0, f"Showing the first {len(rows):,} of {table.get('total_rows', 0):,} rows.", self.f["muted"])
        return ws.name

    _TEXT_NUM = re.compile(r"^([+\-\u2212]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%?)$")

    def _fmt(self, num_format: str = "", bold: bool = False, align: str = ""):
        key = (num_format, bold, align)
        cache = self.__dict__.setdefault("_fmt_cache", {})
        if key not in cache:
            spec: Dict[str, Any] = {}
            if num_format:
                spec["num_format"] = num_format
            if bold:
                spec.update({"bold": True, "bg_color": "#E8F1F9", "top": 1})
            if align:
                spec["align"] = align
            cache[key] = self.wb.add_format(spec)
        return cache[key]

    def _cell(self, ws, r: int, c: int, v: Any, numeric: bool, integer: bool, bold: bool = False) -> None:
        if v is None:
            ws.write_blank(r, c, None); return
        if isinstance(v, str):
            # a number written as text ('22,506', '+46.0%', '\u22129.2%') is a number in the sheet: sortable, summable, chartable
            m = self._TEXT_NUM.match(v.strip())
            if m:
                sign, whole, frac, pct = m.group(1), m.group(2).replace(",", ""), m.group(3) or "", m.group(4)
                val = float(whole + frac) * (-1 if sign in ("-", "\u2212") else 1)
                dec = len(frac) - 1 if frac else 0
                if pct:
                    fmt = ("+" if sign == "+" else "") + "0" + ("." + "0" * dec if dec else "") + "%"
                    ws.write_number(r, c, val / 100.0, self._fmt(fmt + (";-" + fmt.lstrip("+") if sign == "+" else ""), bold, "right")); return
                if "," in v or frac or sign:
                    nf = ("+" if sign == "+" else "") + "#,##0" + ("." + "0" * dec if dec else "")
                    ws.write_number(r, c, val, self._fmt(nf + (";-" + nf.lstrip("+") if sign == "+" else ""), bold, "right")); return
        if bold and not isinstance(v, (int, float, bool)):
            ws.write_string(r, c, str(v), self._fmt("", True)); return
        if bold and isinstance(v, (int, float)) and not isinstance(v, bool):
            ws.write_number(r, c, v, self._fmt("#,##0" if integer else "#,##0.00", True, "right")); return
        if isinstance(v, bool):
            ws.write_boolean(r, c, v); return
        if isinstance(v, (int, float)):
            ws.write_number(r, c, v, self.f["int"] if integer else (self.f["num"] if numeric else None)); return
        if isinstance(v, (dt.date, dt.datetime)):
            ws.write_datetime(r, c, v, self.f["date"]); return
        s = str(v)
        if len(s) > 32000:
            s = s[:32000]
        if s.startswith("=") and safe_formula(s):
            ws.write_formula(r, c, s, self.f["num"] if "num" in self.f else None); return      # a plain calculation over cells of this workbook
        if s.startswith(("=", "+", "-", "@")) and not re.match(r"^-?\d", s):
            ws.write_string(r, c, s)   # never let other text become a formula (formula injection)
        else:
            ws.write_string(r, c, s)

    # ---- charts -------------------------------------------------------------
    def _ensure_chart_sheets(self) -> None:
        if self.charts_ws is None:
            self.charts_ws = self.wb.add_worksheet(self.sheet_name("Charts"))
            self.charts_ws.hide_gridlines(2)
            self.charts_ws.write(0, 0, "Charts", self.f["h1"])
            self.charts_row = 2
        if self.data_ws is None:
            self.data_ws = self.wb.add_worksheet(self.sheet_name("ChartData"))
            self.data_ws.hide()

    def chart(self, spec: Dict[str, Any], caption: str = "") -> None:
        self._ensure_chart_sheets()
        ws = self.charts_ws
        title = caption or spec.get("title") or "Chart"
        t = spec["type"]
        ws.write(self.charts_row, 0, title, self.f["h2"])
        self.charts_row += 1
        try:
            if t == "heatmap":
                self._heatmap(spec)
                return
            if t in NATIVE:
                ch = self._native(spec)
                if ch is not None:
                    ws.insert_chart(self.charts_row, 0, ch, {"x_scale": 1.6, "y_scale": 1.3})
                    self.charts_row += 21
                    return
        except Exception as exc:  # noqa: BLE001
            log.warning("Native Excel chart failed for %s, using an image: %s", t, exc)
        png = common.chart_png(spec, 900, 480)
        self.charts_row += self._insert_png(ws, self.charts_row, png, 720)

    def _put_series(self, labels: Optional[List[Any]], series: List[Dict[str, Any]], numeric_x: bool = False) -> Tuple[str, int, int, int]:
        """Write labels + series values to ChartData; return (sheet, first_row, last_row, first_col)."""
        ws = self.data_ws
        r0 = self.data_row
        ws.write(r0, 0, "Category")
        for si, sr in enumerate(series):
            ws.write(r0, si + 1, sr.get("name") or f"Series {si + 1}")
        n = len(labels) if labels is not None else max(len(sr["values"]) for sr in series)
        for i in range(n):
            if labels is not None:
                lv = labels[i]
                (ws.write_number if numeric_x and common.is_number(lv) else ws.write)(r0 + 1 + i, 0, lv)
            for si, sr in enumerate(series):
                v = sr["values"][i] if i < len(sr["values"]) else None
                if v is None:
                    ws.write_blank(r0 + 1 + i, si + 1, None)
                else:
                    ws.write_number(r0 + 1 + i, si + 1, float(v))
        self.data_row = r0 + n + 3
        return ws.name, r0, r0 + n, 0

    def _native(self, spec: Dict[str, Any]):
        t = spec["type"]
        labels = spec.get("labels") or []
        series = spec.get("series") or []
        ctype, subtype = NATIVE[t]
        sheet = None
        if t == "scatter":
            ch = self.wb.add_chart({"type": "scatter", "subtype": "marker_only"})
            for si, sr in enumerate(series):
                xs = [p["x"] for p in sr["values"]]; ys = [p["y"] for p in sr["values"]]
                sheet, r0, r1, _ = self._put_series(xs, [{"name": sr["name"], "values": ys}], numeric_x=True)
                ch.add_series({"name": sr["name"], "categories": [sheet, r0 + 1, 0, r1, 0], "values": [sheet, r0 + 1, 1, r1, 1],
                               "marker": {"type": "circle", "size": 5, "fill": {"color": COLORS[si % len(COLORS)]}, "border": {"none": True}}})
        elif t == "candlestick":
            ohlc = series[0]["values"]            # [open, close, low, high]
            ws = self.data_ws; r0 = self.data_row
            for j, h in enumerate(("Date", "Open", "High", "Low", "Close")):
                ws.write(r0, j, h)
            for i, (lab, v) in enumerate(zip(labels, ohlc)):
                ws.write(r0 + 1 + i, 0, lab)
                for j, val in enumerate((v[0], v[3], v[2], v[1])):
                    ws.write_number(r0 + 1 + i, 1 + j, float(val))
            r1 = r0 + len(ohlc); self.data_row = r1 + 3; sheet = ws.name
            ch = self.wb.add_chart({"type": "stock"})
            for j, name in enumerate(("Open", "High", "Low", "Close")):
                ch.add_series({"name": name, "categories": [sheet, r0 + 1, 0, r1, 0], "values": [sheet, r0 + 1, 1 + j, r1, 1 + j],
                               "line": {"none": True}, "marker": {"type": "none"}})
            ch.set_up_down_bars({"up": {"fill": {"color": "#1B7F4F"}}, "down": {"fill": {"color": "#B3261E"}}})
            ch.set_high_low_lines()
        elif t == "funnel":
            order = sorted(range(len(labels)), key=lambda i: -(series[0]["values"][i] or 0))
            labels = [labels[i] for i in order]; vals = [series[0]["values"][i] for i in order]
            sheet, r0, r1, _ = self._put_series(labels, [{"name": series[0].get("name") or "Value", "values": vals}])
            ch = self.wb.add_chart({"type": "bar"})
            ch.add_series({"name": [sheet, r0, 1], "categories": [sheet, r0 + 1, 0, r1, 0], "values": [sheet, r0 + 1, 1, r1, 1],
                           "fill": {"color": COLORS[0]}, "gap": 30, "data_labels": {"value": True}})
            ch.set_y_axis({"reverse": True})
        else:
            sheet, r0, r1, _ = self._put_series(labels, series)
            if t == "mixed":
                bars = [i for i, sr in enumerate(series) if sr.get("type") != "line"]
                lines = [i for i, sr in enumerate(series) if sr.get("type") == "line"]
                ch = self.wb.add_chart({"type": "column"})
                for si in bars:
                    ch.add_series(self._ser(sheet, r0, r1, si, "column"))
                if lines:
                    ln = self.wb.add_chart({"type": "line"})
                    for si in lines:
                        ln.add_series(self._ser(sheet, r0, r1, si, "line"))
                    ch.combine(ln)
            else:
                opts = {"type": ctype}
                if subtype:
                    opts["subtype"] = subtype
                elif spec.get("stacked"):
                    opts["subtype"] = "stacked"
                ch = self.wb.add_chart(opts)
                for si in range(len(series)):
                    ch.add_series(self._ser(sheet, r0, r1, si, ctype, pie=t in ("pie", "doughnut"), histogram=t == "histogram"))
                if t == "doughnut":
                    ch.set_hole_size(50)
        ch.set_title({"name": spec.get("title") or "", "name_font": {"size": 12, "bold": True, "color": "#032A50"}})
        ch.set_legend({"position": "bottom" if len(series) > 1 or t in ("pie", "doughnut") else "none", "font": {"size": 9}})
        ch.set_chartarea({"border": {"none": True}})
        ch.set_plotarea({"border": {"none": True}})
        if t not in ("pie", "doughnut", "radar"):
            ch.set_x_axis({"name": spec.get("x_label") or "", "num_font": {"size": 9, "rotation": -45 if len(labels) > 8 else 0}, "major_gridlines": {"visible": False}})
            vf = spec.get("value_format") or {}                      # % on a share (and a scale that stops at 100), thousands separators on counts
            y_opts = {"name": spec.get("y_label") or "", "num_font": {"size": 9}, "major_gridlines": {"visible": True, "line": {"color": "#E8F1F9"}},
                      "num_format": '0.##"%"' if vf.get("kind") == "percent" else "#,##0.##"}
            if vf.get("axis_max"):
                y_opts.update({"min": 0, "max": vf["axis_max"], "major_unit": vf["axis_max"] / 4})
            ch.set_y_axis(y_opts)
        return ch

    def _ser(self, sheet: str, r0: int, r1: int, si: int, ctype: str, pie: bool = False, histogram: bool = False) -> Dict[str, Any]:
        col = si + 1
        s: Dict[str, Any] = {"name": [sheet, r0, col], "categories": [sheet, r0 + 1, 0, r1, 0], "values": [sheet, r0 + 1, col, r1, col]}
        color = COLORS[si % len(COLORS)]
        if pie:
            s["points"] = [{"fill": {"color": COLORS[i % len(COLORS)]}, "border": {"color": "#FFFFFF"}} for i in range(r1 - r0)]
            s["data_labels"] = {"percentage": True, "category": True, "separator": "\n", "font": {"size": 9}}
        elif ctype in ("line", "radar"):
            s["line"] = {"color": color, "width": 2}; s["marker"] = {"type": "circle", "size": 5, "fill": {"color": color}, "border": {"color": color}}
        elif ctype == "area":
            s["fill"] = {"color": color, "transparency": 60}; s["line"] = {"color": color}
        else:
            s["fill"] = {"color": color}; s["border"] = {"none": True}
            if histogram:
                s["gap"] = 5
        return s

    def _heatmap(self, spec: Dict[str, Any]) -> None:
        ws = self.charts_ws
        labels = spec["labels"]; ylabels = spec["y_labels"]; matrix = spec["series"][0]["values"]
        r0 = self.charts_row
        ws.write(r0, 0, "", self.f["hdr"])
        for ci, l in enumerate(labels):
            ws.write(r0, 1 + ci, str(l), self.f["hdr"])
        for ri, yl in enumerate(ylabels):
            ws.write(r0 + 1 + ri, 0, str(yl), self.f["hdr"])
            row = matrix[ri] if ri < len(matrix) else []
            for ci in range(len(labels)):
                v = row[ci] if ci < len(row) else None
                if v is None:
                    ws.write_blank(r0 + 1 + ri, 1 + ci, None)
                else:
                    ws.write_number(r0 + 1 + ri, 1 + ci, float(v), self.f["num"] if not float(v).is_integer() else self.f["int"])
        ws.conditional_format(r0 + 1, 1, r0 + len(ylabels), len(labels), {"type": "3_color_scale", "min_color": "#E8F1F9", "mid_color": "#3FA9F5", "max_color": "#032A50"})
        ws.set_column(1, len(labels), 10)
        self.charts_row = r0 + len(ylabels) + 3

    # ---- misc sheets ---------------------------------------------------------
    def image_sheet_item(self, name: str, png: bytes, caption: str) -> None:
        self._ensure_chart_sheets()
        ws = self.charts_ws
        ws.write(self.charts_row, 0, caption or name, self.f["h2"]); self.charts_row += 1
        self.charts_row += self._insert_png(ws, self.charts_row, png, 640)

    def _insert_png(self, ws, row: int, png: bytes, target_w: int) -> int:
        """Insert a PNG scaled to target_w pixels wide; return the number of rows it occupies (+1 gap)."""
        try:
            from PIL import Image
            w, h = Image.open(io.BytesIO(png)).size
        except Exception:  # noqa: BLE001
            w, h = target_w, int(target_w * 0.55)
        scale = min(1.0, target_w / max(1, w))
        ws.insert_image(row, 0, "chart.png", {"image_data": io.BytesIO(png), "x_scale": scale, "y_scale": scale})
        return int(h * scale / 20) + 2

    def queries_sheet(self, queries: List[Dict[str, Any]]) -> None:
        if not queries:
            return
        ws = self.wb.add_worksheet(self.sheet_name("Queries"))
        hdr = ["Query id", "Purpose", "Source", "Rows", "Elapsed ms", "Executed at", "SQL"]
        for ci, h in enumerate(hdr):
            ws.write(0, ci, h, self.f["hdr"])
        for ri, q in enumerate(queries, start=1):
            ws.write(ri, 0, q.get("query_id")); ws.write(ri, 1, q.get("purpose", ""), self.f["text"])
            ws.write(ri, 2, f"{q.get('env', '')}/{q.get('db', '')}".strip("/")); ws.write(ri, 3, q.get("row_count") or 0, self.f["int"])
            ws.write(ri, 4, q.get("elapsed_ms") or 0, self.f["int"]); ws.write(ri, 5, str(q.get("executed_at", "")))
            ws.write(ri, 6, q.get("sql", ""), self.f["sql"])
            ws.set_row(ri, min(400, 15 * (1 + q.get("sql", "").count("\n"))))
        ws.set_column(0, 0, 9); ws.set_column(1, 1, 36); ws.set_column(2, 2, 12); ws.set_column(3, 5, 12); ws.set_column(6, 6, 110)
        ws.freeze_panes(1, 0)

    def close(self) -> bytes:
        self.wb.close()
        return self.buf.getvalue()


def _table_name(sheet: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_]", "_", sheet)
    if not n or n[0].isdigit():
        n = "T_" + n
    return n[:40]


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #

def render_sheets(table: Dict[str, Any], charts: Optional[List[Dict[str, Any]]] = None, theme: Optional[Dict[str, Any]] = None) -> bytes:
    """create_file kind=xlsx: {"sheets": [{name, columns, rows}]} or {columns, rows}; charts = validated specs."""
    book = _Book(theme)
    sheets = table["sheets"] if "sheets" in table else [{"name": "Data", **table}]
    for i, sh in enumerate(sheets[:30]):
        cols = [str(c) for c in sh.get("columns", [])]
        rows = [list(r) for r in sh.get("rows", [])]
        book.table_sheet(sh.get("name") or f"Sheet{i + 1}", {"columns": cols, "rows": rows, "truncated": False, "total_rows": len(rows)})
    for spec in charts or []:
        book.chart(spec)
    return book.close()


def render_report_xlsx(user_id: int, conversation_id: int, rep: Dict[str, Any], appendix: List[Dict[str, Any]]) -> bytes:
    s = get_config().settings
    book = _Book(rep.get("theme"))
    ws = book.wb.add_worksheet(book.sheet_name("Summary"))
    ws.hide_gridlines(2)
    ws.set_column(0, 0, 3); ws.set_column(1, 1, 100)
    ws.write(1, 1, rep["title"], book.f["title"])
    r = 2
    if rep.get("subtitle"):
        ws.write(r, 1, rep["subtitle"], book.f["sub"]); r += 1
    ws.write(r, 1, f"{rep.get('env', '')} / {rep.get('db', '')}  ·  {dt.datetime.now():%d %b %Y %H:%M}  ·  Spectrum Data Analysis Agent", book.f["muted"]); r += 2
    for sec in rep["sections"]:
        if not sec["blocks"]:
            continue
        ws.write(r, 1, sec["title"], book.f["h1"]); r += 1
        for b in sec["blocks"]:
            t = b["type"]
            if t == "markdown":
                text = _markdown_plain(b["text"])
                ws.write(r, 1, text, book.f["text"]); ws.set_row(r, min(400, 15 * (1 + len(text) // 110 + text.count("\n")))); r += 1
            elif t == "kpis":
                for ci, it in enumerate(b["items"][:6]):
                    ws.write(r, 1 + ci, it["label"], book.f["kpi_label"]); ws.write(r + 1, 1 + ci, it["value"], book.f["kpi_value"])
                    ws.write(r + 2, 1 + ci, it.get("delta", ""), book.f["kpi_" + it.get("tone", "neutral")])
                    if ci:
                        ws.set_column(1 + ci, 1 + ci, 18)
                r += 4
            elif t == "table":
                try:
                    table = common.materialise_table(user_id, conversation_id, b, None)
                except Exception as exc:  # noqa: BLE001
                    ws.write(r, 1, f"[table unavailable: {exc}]", book.f["muted"]); r += 1; continue
                name = book.table_sheet(b.get("caption") or b.get("dataset") or "Table", table, b.get("caption", ""))
                ws.write_url(r, 1, f"internal:'{name}'!A1", string=f"Table: {b.get('caption') or name}  ({table['total_rows']:,} rows -> sheet {name})"); r += 1
            elif t == "chart":
                book.chart(b["spec"], b.get("caption", ""))
                ws.write(r, 1, f"Chart: {b.get('caption') or b['spec'].get('title') or ''}  (see Charts sheet)", book.f["muted"]); r += 1
            elif t == "diagram":
                png = common.diagram_png(b["code"])
                if png:
                    book.image_sheet_item("diagram.png", png, b.get("caption") or "Diagram")
                    ws.write(r, 1, f"Diagram: {b.get('caption') or ''}  (see Charts sheet)", book.f["muted"]); r += 1
                else:
                    ws.write(r, 1, (b.get("caption") or "Diagram") + "\n" + b["code"], book.f["sql"]); ws.set_row(r, min(300, 13 * (2 + b["code"].count("\n")))); r += 1
            elif t == "code":
                ws.write(r, 1, (b.get("caption") + "\n" if b.get("caption") else "") + b["code"], book.f["sql"]); ws.set_row(r, min(300, 13 * (2 + b["code"].count("\n")))); r += 1
            elif t == "image":
                try:
                    from .. import images as _images
                    data, ext = _images.resolve(user_id, conversation_id, b.get("source") or f"file:{b.get('file_id')}")
                    if ext in ("png", "jpeg"):
                        book.image_sheet_item(b.get("file_name") or f"image.{ext}", data, b.get("caption") or b.get("file_name") or "Image")
                except Exception:  # noqa: BLE001
                    pass
        r += 1
    book.queries_sheet(appendix)
    return book.close()


def _markdown_plain(text: str) -> str:
    out = []
    for node in common.parse_markdown(text):
        t = node["type"]
        if t == "heading":
            out.append(common.plain(node["text"]).upper())
        elif t == "para" or t == "quote":
            out.append(common.plain(node["text"]))
        elif t in ("bullets", "numbered"):
            out.extend((f"{i + 1}. " if t == "numbered" else "• ") + common.plain(x) for i, x in enumerate(node["items"]))
        elif t == "table":
            out.append(" | ".join(node["columns"]))
            out.extend(" | ".join(r) for r in node["rows"])
        elif t == "code":
            out.append(node["code"])
    return "\n".join(out)
