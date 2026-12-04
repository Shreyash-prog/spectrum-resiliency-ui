"""
Critique layer (v7.2): a second opinion on every answer before (and as) it reaches the person.

Five critics, cheapest first; four need no model call:

  sql       every OK SELECT against the brief and the decisions: a time window asked but no date predicate; the
            decided date column not the one used; a decided exclusion not applied; a truncated raw result the answer
            is built on; the grain asked ("by region") missing from GROUP BY; the query advisor's notes
  numbers   every figure in the answer text must be traceable to a query result or a dataset (exact, scaled K/M/B,
            or a share of a column total); the most damaging failure class is a fluent answer with an invented or
            mis-copied number
  contract  the answer contract: a section per ask, "Reading this as" on generic requests, assumptions when NO
            QUESTIONS, truncation mentioned, files named in the answer exist and are not empty
  visual    chart specs: a pie over time, too many slices, empty series, label/value mismatch; build warnings
  model     (optional, one call, no tools) does the prose claim things no query supports; does it answer the
            question asked; are caveats stated. Haiku/Sonnet on the person's own seat; strict JSON out.

A finding is {critic, severity info|warn|block, code, text, ask?, sql_index?, fixed?}. Blocking findings trigger one
bounded repair run (claude_runner); the rest are shown under the answer with the engine that raised them. The MCP
tool `critique()` runs the deterministic critics on the draft before the answer is written, so the agent fixes the
cheap problems itself. Everything here is pure or read-only; nothing writes to Oracle.
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

log = logging.getLogger("daa.critique")

SEVERITY_RANK = {"info": 0, "warn": 1, "block": 2}
ENGINE_OF = {"sql": "discovery / agent", "numbers": "agent", "contract": "communication / agent", "visual": "presentation", "model": "agent"}

_DATE_WORDS = re.compile(r"\b(last|past|previous|trailing|next)\s+(\d+|one|two|three|six|twelve)?\s*(day|week|month|quarter|year)s?\b|\b(ytd|year to date|mtd|qtd|this (year|month|quarter|week)|q[1-4]\b|fy\s?\d{2,4}|20\d\d|since \d{4})", re.I)
_DATE_PRED = re.compile(r"\b(SYSDATE|CURRENT_DATE|SYSTIMESTAMP|TRUNC\s*\(|ADD_MONTHS|TO_DATE|DATE\s*'|TIMESTAMP\s*'|INTERVAL|EXTRACT\s*\(|LAST_DAY|NEXT_DAY|BETWEEN\s+DATE|TO_CHAR\s*\([^)]*(YYYY|MM))", re.I)
_DATE_COL = re.compile(r"\b([A-Z][A-Z0-9_]*(?:_DT|_DATE|_TS|_TIME|DATE|_DAY|_MONTH|_YEAR|_PERIOD|_DTTM))\b")
_AGG = re.compile(r"\b(SUM|AVG|MIN|MAX|COUNT|MEDIAN|STDDEV|LISTAGG)\s*\(", re.I)
_META_TABLES = ("ALL_TAB_COLUMNS", "ALL_TABLES", "USER_TAB", "DBA_", "ALL_CONSTRAINTS", "ALL_IND", "V$", "ALL_OBJECTS", "ALL_PART", "ALL_TAB_COMMENTS", "ALL_COL_COMMENTS")
_IDENT = re.compile(r"\b[A-Z][A-Z0-9_]{2,}(?:\.[A-Z][A-Z0-9_]+)?\b")


def finding(critic: str, severity: str, code: str, text: str, ask: Optional[int] = None, sql_index: Optional[int] = None) -> Dict[str, Any]:
    return {"critic": critic, "severity": severity, "code": code, "text": text[:400], "ask": ask, "sql_index": sql_index, "fixed": False}


# --------------------------------------------------------------------------- #
# SQL critic
# --------------------------------------------------------------------------- #

def decision_columns(decisions: Iterable[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """{date: {COL,...}, exclude: {COL,...}} from the active decisions (identifier-looking names only)."""
    out: Dict[str, Set[str]] = {"date": set(), "exclude": set()}
    for d in decisions or []:
        if d.get("stale"):
            continue
        k, v = str(d.get("k") or "").lower(), str(d.get("v") or "")
        names = {n.split(".")[-1] for n in _IDENT.findall(v) if "_" in n or "." in n}
        if not names:
            continue
        if "date" in k or "time axis" in k or "load date" in v.lower():
            out["date"] |= names
        if "exclu" in k or v.lower().startswith("exclude") or "exclude" in v.lower():
            out["exclude"] |= names
    return out


def _catalog_columns(target: Any, sources: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """{COLUMN: column dict} over the SQL's source tables, from the catalog (empty when the catalog is not there)."""
    if target is None:
        return {}
    try:
        from . import catalog
        cat = catalog.get(target) or {}
    except Exception:  # noqa: BLE001
        return {}
    want = {s.upper() for s in sources} | {s.upper().split(".")[-1] for s in sources}
    cols: Dict[str, Dict[str, Any]] = {}
    for t in cat.get("tables", []):
        full = f"{t['schema']}.{t['table']}".upper()
        if full in want or t["table"].upper() in want:
            for c in t.get("columns") or []:
                cols.setdefault(c["name"].upper(), {**c, "table": full})
    return cols


def _group_by_text(sql: str) -> str:
    m = re.search(r"\bGROUP\s+BY\s+(.*?)(?:\bHAVING\b|\bORDER\s+BY\b|\bFETCH\b|\bUNION\b|\)|$)", sql, re.I | re.S)
    return (m.group(1) if m else "")


def question_grain(question: str) -> List[str]:
    """Words after 'by' / 'per' in the question: 'activations by region per month' -> ['region', 'month']."""
    low = (question or "").lower()
    out: List[str] = []
    for m in re.finditer(r"\b(?:by|per|for each|across)\s+([a-z][a-z_]+)(?:\s+(?:and|,)\s+([a-z][a-z_]+))?", low):
        for g in m.groups():
            # "by understanding the lineage", "by checking", "by using X", "by any chance": a way of working, not a breakdown ("by region")
            if g and (g.endswith("ing") or g in ("default", "chance", "mistake", "hand", "itself", "way", "means", "design", "definition", "nature", "then", "tomorrow", "today", "yesterday")):
                continue
            if g and g not in ("the", "a", "an", "all", "each", "every", "total", "default", "far", "now", "me", "us", "now", "then", "year", "month", "week", "day", "quarter") and len(g) > 2:
                out.append(g)
    return list(dict.fromkeys(out))[:4]


def sql_critic(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    from . import sqlintel
    out: List[Dict[str, Any]] = []
    cons = ctx.get("constraints") or {}
    question = ctx.get("question") or ""
    wants_window = bool(cons.get("time_window") or cons.get("dates_mentioned") or _DATE_WORDS.search(question))
    dcols = decision_columns(ctx.get("decisions") or [])
    grain = question_grain(question)
    blocked = 0
    # v7.5: the queries whose results the answer's figures came from, plus the ones that produced a dataset. When the
    # number critic could tell, the per-query window / sample findings apply to those only -- an exploratory
    # "SELECT DISTINCT region" has no date window and never needed one.
    fed_ids = {t[1] for t in (ctx.get("fed_sources") or set()) if isinstance(t, tuple) and t[0] == "query"}
    fed_known = bool(fed_ids)
    for i, q in enumerate(ctx.get("sqls") or []):
        if q.get("status") == "GUARD_BLOCKED":
            blocked += 1
            continue
        if q.get("status") not in (None, "OK"):
            continue
        fed = (not fed_known) or q.get("dataset") or (q.get("query_id") in fed_ids)
        sql = str(q.get("sql") or "")
        up = sql.upper()
        if not sql.strip() or any(m in up for m in _META_TABLES) or " FROM DUAL" in up and "JOIN" not in up:
            continue
        try:
            lin = sqlintel.lineage(sql)
        except Exception:  # noqa: BLE001
            continue
        sources = lin.get("sources") or []
        if not sources:
            continue
        cols = _catalog_columns(ctx.get("target"), sources)
        date_cols_here = {c for c, meta in cols.items() if _DATE_COL.match(c) or str(meta.get("type") or "").upper().startswith(("DATE", "TIMESTAMP"))}
        referenced_dates = set(_DATE_COL.findall(up)) | {c for c in date_cols_here if re.search(r"\b" + re.escape(c) + r"\b", up)}
        filters_text = " ".join(lin.get("filters") or []).upper()
        has_date_pred = bool(_DATE_PRED.search(filters_text)) or any(re.search(r"\b" + re.escape(c) + r"\b", filters_text) for c in referenced_dates)
        # a) time window asked, no date predicate (only when the tables have a date column to filter on, or the window is explicit)
        if fed and wants_window and not has_date_pred and (date_cols_here or not cols) and not any(s.upper().startswith(("DIM_", "D_")) for s in sources if len(sources) == 1):
            out.append(finding("sql", "warn", "date_filter_missing", f"the question has a time window ({', '.join(cons.get('time_window') or cons.get('dates_mentioned') or ['as worded'])}) but query {i + 1} has no date predicate", sql_index=i))
        # b) decided date column not the one used
        if dcols["date"] and referenced_dates:
            decided_here = {c for c in dcols["date"] if c in cols} if cols else set(dcols["date"])
            if decided_here and not (referenced_dates & decided_here):
                out.append(finding("sql", "warn", "decided_date_column_unused", f"the decision says to use {', '.join(sorted(decided_here))} as the date column, but query {i + 1} slices on {', '.join(sorted(referenced_dates)[:3])}", sql_index=i))
        # c) decided exclusion not applied
        for c in sorted(dcols["exclude"]):
            if (not cols or c in cols) and not re.search(r"\b" + re.escape(c) + r"\b", filters_text):
                out.append(finding("sql", "warn", "decided_exclusion_missing", f"the decision excludes rows by {c}, but query {i + 1} has no filter on it", sql_index=i))
        # d) truncated raw result
        if fed and q.get("truncated") and not lin.get("has_group_by") and not _AGG.search(sql):
            out.append(finding("sql", "warn", "truncated_sample", f"query {i + 1} returned the row cap ({q.get('row_count')} rows) without aggregation: figures taken from it describe a sample, not the whole", sql_index=i))
        # e) grain asked vs GROUP BY
        if grain and lin.get("has_group_by"):
            from . import discovery
            gb = " ".join(discovery.tokens(_group_by_text(sql)))
            missing = [g for g in grain if g not in gb and discovery.tokens(g) and discovery.tokens(g)[0] not in gb]
            if missing and len(missing) == len(grain):
                out.append(finding("sql", "info", "grain_mismatch", f"the question asks for figures by {', '.join(grain)}, query {i + 1} groups by {_group_by_text(sql).strip()[:80] or '?'}", sql_index=i))
        # f) advisor notes
        if ctx.get("target") is not None:
            try:
                for a in sqlintel.advise(ctx["target"], sql)[:3]:
                    out.append(finding("sql", "info", "advice", f"query {i + 1}: {a.get('text')}", sql_index=i))
            except Exception:  # noqa: BLE001
                pass
    if blocked:
        out.append(finding("sql", "info", "guard_blocked", f"{blocked} statement{'s' if blocked != 1 else ''} rejected by the SQL guard during this run (nothing reached the database)"))
    return out


# --------------------------------------------------------------------------- #
# Number critic
# --------------------------------------------------------------------------- #

_NUM = re.compile(r"(?<![\w.\-/])(?P<sign>[-−](?=[$€£]?\s?\d))?(?P<cur>[$€£])?\s?(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?\s?(?P<suf>%|percent|pct|bn|billion|million|thousand|[kKmMbB](?![a-zA-Z]))?(?!\w|\.\d)")
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
_SKIP_BEFORE = re.compile(r"(?:\b(?:q|w|fy|v|ask|step|section|page|row|rows|id|no\.?|#|line|version|part|week|day)\s?)$", re.I)


def strip_code(text: str) -> str:
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"`[^`\n]*`", " ", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"\b\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?\b", " ", t)      # dates and timestamps
    t = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", t)                                # clock times
    t = re.sub(r"\b\d{4}-W\d{2}\b", " ", t)                                            # ISO weeks
    t = re.sub(r"\b(?:19|20)\d{2}\s?[-–/]\s?(?:19|20)?\d{2}\b", " ", t)                # year ranges
    return t


def numbers_in(text: str) -> List[Dict[str, Any]]:
    """Significant figures in prose: value, kind (plain|percent|money), display precision, the snippet around it."""
    t = strip_code(text)
    out: List[Dict[str, Any]] = []
    for m in _NUM.finditer(t):
        cur, whole, frac, suf = m.group("cur"), m.group("whole"), m.group("frac") or "", (m.group("suf") or "").lower()
        sign = -1.0 if m.group("sign") else 1.0                                         # v7.5: "-12 %" is a figure too
        before = t[max(0, m.start() - 12):m.start()]
        if _SKIP_BEFORE.search(before):
            continue
        raw = whole.replace(",", "") + frac
        try:
            v = float(raw)
        except ValueError:
            continue
        kind = "percent" if suf in ("%", "percent", "pct") else ("money" if cur else "plain")
        scale = _SCALE.get(suf, 1.0) if kind != "percent" else 1.0
        is_year = kind == "plain" and not cur and "," not in whole and not frac and not suf and 1900 <= v <= 2100
        if is_year:
            continue
        if kind == "plain" and scale == 1.0 and not frac and v < 100 and "," not in whole:
            continue                                                                   # "3 regions", "top 10": not figures
        decimals = len(frac) - 1 if frac else 0
        prec = (10 ** -decimals) * scale
        out.append({"text": m.group(0).strip(), "value": sign * v * scale, "kind": kind, "prec": prec, "at": m.start(), "scaled": scale != 1.0,
                    "context": t[max(0, m.start() - 40):m.end() + 40].replace("\n", " ").strip()})
    return out


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    try:
        import decimal
        if isinstance(v, decimal.Decimal):
            return float(v)
    except Exception:  # noqa: BLE001
        pass
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        if re.fullmatch(r"[-+]?\d+(\.\d+)?", s):
            return float(s)
    return None


class ValuePool:
    """Every number an answer could legitimately quote, kept per source (a query result or a dataset):

      cells        -- the raw numeric cells
      aggregates   -- per-column sum / average / min / max, row counts, dataset statistics
      percents     -- shares of a column total, growth between extremes, and (v7.5) growth between consecutive rows of a
                      column and the percentage difference between two numeric columns of the same row
      deltas       -- (v7.5) differences between two numeric columns of a row and between consecutive rows

    v7.5 also changed how a figure is matched (see supports): the loose "within 2 %" rule applies to aggregates only --
    a figure the agent may have rounded itself -- never to raw cells, which made any figure pass against a wide result.
    Sources are kept newest-first when the pool is full, so the queries that most likely fed the answer stay in it.
    Matching ignores the sign (a "drop of 12 %" is -12 in the data)."""
    MAX_VALUES = 250_000
    MAX_PER_SOURCE = 60_000
    DERIVE_ROWS = 2000                                # shares of a column total
    DERIVE_SMALL = 200                                # growth / differences: only on small, aggregated results (a time series, a comparison)
    DERIVE_COLS = 4
    PIVOT_ROWS = 40                                   # group totals and row-to-row changes: only on a result small enough to be read as a pivot

    def __init__(self) -> None:
        self.chunks: List[Dict[str, Any]] = []          # newest last: {"tag", "cells", "aggregates", "roundable", "percents", "deltas"}
        self.sources = 0

    # ---- compatibility views (older callers and tests read .values / .percents) ----
    @property
    def values(self) -> List[float]:
        out: List[float] = []
        for c in self.chunks:
            out.extend(c["cells"]); out.extend(c["aggregates"]); out.extend(c["roundable"]); out.extend(c["deltas"])
        return out

    @property
    def percents(self) -> List[float]:
        out: List[float] = []
        for c in self.chunks:
            out.extend(c["percents"])
        return out

    def _push(self, chunk: Dict[str, Any]) -> None:
        for k in ("cells", "aggregates", "roundable", "percents", "deltas"):
            chunk[k] = chunk[k][: self.MAX_PER_SOURCE]
        self.chunks.append(chunk)
        self.sources += 1
        total = sum(len(c["cells"]) + len(c["aggregates"]) + len(c["roundable"]) + len(c["percents"]) + len(c["deltas"]) for c in self.chunks)
        while total > self.MAX_VALUES and len(self.chunks) > 1:
            old = self.chunks.pop(0)                    # drop the oldest source, keep the newest ones whole
            total -= len(old["cells"]) + len(old["aggregates"]) + len(old["roundable"]) + len(old["percents"]) + len(old["deltas"])

    def add_rows(self, columns: Sequence[str], rows: Sequence[Sequence[Any]], row_count: Optional[int] = None, tag: Any = None) -> None:
        if not rows and row_count is None:
            return
        cols = len(columns or [])
        nums: List[List[Optional[float]]] = [[] for _ in range(cols)]
        for r in rows or []:
            for i in range(cols):
                nums[i].append(_num(r[i]) if i < len(r) else None)
        chunk: Dict[str, Any] = {"tag": tag, "cells": [], "aggregates": [], "roundable": [], "percents": [], "deltas": []}
        present = [[x for x in col if x is not None] for col in nums]
        numeric_cols = [i for i in range(cols) if present[i]]
        for i in numeric_cols:
            vals = present[i]
            chunk["cells"].extend(vals)
            total = sum(vals)
            chunk["roundable"].extend([total, total / len(vals)])             # a total or an average the answer may round
            chunk["aggregates"].extend([max(vals), min(vals), float(len(vals))])
            if total > 0 and len(vals) <= self.DERIVE_ROWS:
                chunk["percents"].extend(x / total * 100 for x in vals)
                if len(vals) >= 2:
                    chunk["percents"].append((max(vals) - min(vals)) / max(abs(min(vals)), 1e-9) * 100)
            # v7.5: growth and change between consecutive rows (month-over-month, week-over-week)
            if 2 <= len(vals) <= self.DERIVE_SMALL:
                for a, b in zip(vals, vals[1:]):
                    chunk["deltas"].append(b - a)
                    if a:
                        chunk["percents"].append((b - a) / abs(a) * 100)
        # v7.5: differences and percentage differences between two numeric columns of the same row (actual vs target,
        # this year vs last year, share of a total column)
        pairs = numeric_cols[: self.DERIVE_COLS]
        if len(pairs) >= 2 and len(rows or []) <= self.DERIVE_SMALL:
            for ai in range(len(pairs)):
                for bi in range(ai + 1, len(pairs)):
                    ca, cb = nums[pairs[ai]], nums[pairs[bi]]
                    for a, b in zip(ca, cb):
                        if a is None or b is None:
                            continue
                        chunk["deltas"].append(b - a)
                        if a:
                            chunk["percents"].append((b - a) / abs(a) * 100)
                            chunk["percents"].append(b / abs(a) * 100)
                        if b:
                            chunk["percents"].append((a - b) / abs(b) * 100)
                            chunk["percents"].append(a / abs(b) * 100)
        # A small grouped result is read as a pivot: the answer quotes the total of a group ("64,572 rows on 11-26" = four event types added up), the change of
        # one line between two days ("CALL -7,708, -20.5%") and the change of the totals. (Real run: 13 of 17 such figures were called untraceable, a blocking
        # finding that also sets off a repair pass.)
        n_rows = len(rows or [])
        if 2 <= n_rows <= self.PIVOT_ROWS:
            for i in numeric_cols[: self.DERIVE_COLS]:
                col = nums[i]
                vals = [x for x in col if x is not None]
                for a_i in range(len(vals)):
                    for b_i in range(len(vals)):
                        if a_i != b_i:
                            chunk["deltas"].append(vals[b_i] - vals[a_i])
                            if vals[a_i]:
                                chunk["percents"].append((vals[b_i] - vals[a_i]) / abs(vals[a_i]) * 100)
                for g in [k for k in range(cols) if k not in numeric_cols][:4]:
                    sums: Dict[Any, float] = {}
                    for r_i, r in enumerate(rows or []):
                        if g < len(r) and col[r_i] is not None:
                            sums[str(r[g])] = sums.get(str(r[g]), 0.0) + col[r_i]
                    if not 2 <= len(sums) <= 31 or len(sums) == n_rows:
                        continue                                              # one row per group: nothing was added up
                    tot = list(sums.values())
                    chunk["cells"].extend(tot)
                    for a in tot:
                        for b in tot:
                            if a is not b:
                                chunk["deltas"].append(b - a)
                                if a:
                                    chunk["percents"].append((b - a) / abs(a) * 100)
        chunk["aggregates"].append(float(row_count if row_count is not None else len(rows)))
        chunk["aggregates"].append(float(len(rows)))
        self._push(chunk)

    def add_dataset(self, pq_path: str, max_rows: int = 60_000, tag: Any = None) -> None:
        try:
            import duckdb
            try:
                from .datasets import _ensure_cwd
                _ensure_cwd()
            except Exception:  # noqa: BLE001
                pass
            con = duckdb.connect(database=":memory:")
            try:
                cols = [(r[0], r[1]) for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [pq_path]).fetchall()]
                numeric = [c for c, t in cols if any(k in str(t).upper() for k in ("INT", "DECIMAL", "DOUBLE", "FLOAT", "HUGEINT", "NUMERIC"))][:24]
                total = con.execute("SELECT COUNT(*) FROM read_parquet(?)", [pq_path]).fetchone()[0]
                chunk: Dict[str, Any] = {"tag": tag or pq_path, "cells": [], "aggregates": [float(total)], "roundable": [float(total)], "percents": [], "deltas": []}
                for c in numeric:
                    q = f'SELECT SUM("{c}"), AVG("{c}"), MIN("{c}"), MAX("{c}"), COUNT(DISTINCT "{c}") FROM read_parquet(?)'
                    s, a, mn, mx, nd = con.execute(q, [pq_path]).fetchone()
                    for x in (s, a):
                        if _num(x) is not None:
                            chunk["roundable"].append(float(x))
                    for x in (mn, mx, nd):
                        if _num(x) is not None:
                            chunk["aggregates"].append(float(x))
                    vals = con.execute(f'SELECT DISTINCT "{c}" FROM read_parquet(?) WHERE "{c}" IS NOT NULL LIMIT {max_rows}', [pq_path]).fetchall()
                    chunk["cells"].extend(float(v[0]) for v in vals if _num(v[0]) is not None)
                    if s and float(s) > 0 and nd and nd <= 2000:
                        chunk["percents"].extend(float(v[0]) / float(s) * 100 for v in vals if _num(v[0]) is not None)
                    if len(chunk["cells"]) > self.MAX_PER_SOURCE:
                        break
                self._push(chunk)
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001
            log.info("dataset not read for the number critic: %s", exc)

    def supports(self, n: Dict[str, Any]) -> bool:
        return self.support_of(n) is not None

    def support_of(self, n: Dict[str, Any]) -> Optional[Any]:
        """The tag of the newest source that supports the figure, or None. Exact (within the displayed precision) against
        every value; loose (2 %) only against aggregates and dataset statistics, for a plain figure >= 1000 the answer may
        have rounded itself ("about 48,000")."""
        v, prec = abs(float(n["value"])), n["prec"]
        exact = n["kind"] != "percent" and prec == 1 and not n.get("scaled")        # "999", "48,210": written exactly
        tol = prec / 2.0 if exact else max(prec / 2.0, v * 0.001)
        for c in reversed(self.chunks):
            if n["kind"] == "percent":
                pool = c["percents"] + [x for x in c["cells"] if 0 <= x <= 100]     # a percent column; never a count
            else:
                pool = c["cells"] + c["aggregates"] + c["roundable"] + c["deltas"]
            for x in pool:
                if abs(abs(x) - v) <= tol:
                    return c["tag"] if c["tag"] is not None else True
            if n["kind"] in ("plain", "money") and v >= 1000 and _looks_rounded(n):
                for x in c["roundable"]:                 # only a total or an average may be quoted rounded ("about 48,000")
                    if x and abs(abs(x) - v) / abs(x) <= 0.02:
                        return c["tag"] if c["tag"] is not None else True
        return None


_APPROX = re.compile(r"\b(about|around|roughly|approximately|approx\.?|nearly|almost|close to|some|over|under|just over|just under|~)\s*$", re.I)


def _looks_rounded(n: Dict[str, Any]) -> bool:
    """A figure the answer may have rounded itself: a K/M/B suffix, a round number, or an approximation word before it."""
    if n.get("scaled"):
        return True
    v = abs(float(n["value"]))
    if v >= 1000 and v == int(v) and int(v) % 100 == 0:
        return True
    before = (n.get("context") or "")[: max(0, (n.get("context") or "").find(n.get("text") or "\x00"))]
    return bool(_APPROX.search(before.strip() + " "))


_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$", re.M)


def _table_spans(text: str) -> List[Tuple[int, int]]:
    """Character spans of markdown table rows: figures there were pasted from a result, not asserted in prose."""
    return [(m.start(), m.end()) for m in _TABLE_ROW.finditer(text or "")]


_RANGE_CTX = re.compile(r"\b(about|around|roughly|approximately|between|rang(?:e|ed|es|ing)|from \d|up to|at most|at least)\b|\d\s*(?:[-\u2013\u2014]|to)\s*\d|~", re.I)


def _range_bound(n: Dict[str, Any], pool: "ValuePool") -> bool:
    """A round figure used as the edge of a range the answer describes, with a value of the data within 15 % of it. A figure far from everything measured still fails."""
    v = abs(float(n["value"]))
    if v < 100 or v % 10 or not _RANGE_CTX.search(str(n.get("context") or "")):
        return False
    lo, hi = v * 0.85, v * 1.15
    return any(lo <= abs(x) <= hi for x in pool.values)


def number_critic(ctx: Dict[str, Any], pool: Optional[ValuePool] = None) -> List[Dict[str, Any]]:
    pool = pool or build_pool(ctx)
    if pool.sources == 0:
        return []                                       # nothing ran against the data: nothing to check figures against
    answer = ctx.get("answer") or ""
    nums = numbers_in(answer)
    if not nums:
        return []
    out: List[Dict[str, Any]] = []
    spans = _table_spans(strip_code(answer))
    fed: Set[Any] = set()
    unsupported: List[Dict[str, Any]] = []
    prose_total = 0
    # A figure the person wrote in the question ("50% ... usually 33%") or that an earlier answer of this conversation already established is being repeated, not
    # newly asserted: it is not checked against this run's queries. (Real run: a follow-up that summed up earlier, cited findings drew eight false alarms.)
    given = {(g["kind"], round(abs(float(g["value"])), 6)) for g in numbers_in(str(ctx.get("question") or "") + "\n" + str(ctx.get("earlier_answers") or ""))}
    # Figures the run itself read or wrote outside a query result: a literal in its own SQL ("SALESMAN_NBR=99999" is a code, not a measurement) and what the
    # other tools returned (a table's row count from describe_table, a lineage count). (Real run: "54.4 million" rows and the code 99999 were both flagged.)
    seen_text = "\n".join(str(q.get("sql") or "") for q in ctx.get("sqls") or [] if isinstance(q, dict)) + "\n" + str(ctx.get("tool_text") or "")
    seen = sorted({round(abs(float(v)), 6) for v in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.]*\w)", seen_text[:400_000]) if len(v) < 18})

    def _seen(val: float) -> bool:
        import bisect
        v = abs(float(val))
        if not seen:
            return False
        tol = v * 0.01 if v >= 1000 else 1e-6               # "about 54.4 million" against 54,412,345
        i = bisect.bisect_left(seen, v - tol)
        return i < len(seen) and seen[i] <= v + tol
    for n in nums:
        in_table = any(a <= n["at"] < b for a, b in spans)
        n["in_table"] = in_table
        if (n["kind"], round(abs(float(n["value"])), 6)) in given:
            continue
        src = pool.support_of(n)
        if src is None and n.get("kind") != "percent" and _seen(n["value"]):
            continue
        if src is None and n.get("kind") != "percent" and _range_bound(n, pool):
            continue                                        # "normal days (3,000-6,000 rows)", "about 900-1,076 per day": a rounded edge of values the data does hold
        if src is None and re.search(r"\b(alert|threshold|recommend\w*|suggest\w*|target of|limit of|should (?:be|stay))\b", str(n.get("context") or ""), re.I):
            continue                                        # a limit the answer proposes ("alert on a rate above about 55%") is advice, not a figure from the data
        if src is None:
            unsupported.append(n)
        elif src is not True:
            fed.add(src)
        if not in_table:
            prose_total += 1
    ctx["fed_sources"] = fed                            # read by the SQL critic: which queries actually fed the answer
    for n in unsupported[:8]:
        out.append(finding("numbers", "warn", "number_unsupported", f"\"{n['text']}\" does not appear in any query result or dataset of this run (…{n['context'][:90]}…)"))
    # v7.5: the block counts prose figures only -- a pasted table row is the agent quoting the data, not asserting a figure
    bad_prose = [n for n in unsupported if not n.get("in_table")]
    if len(bad_prose) >= 3 and len(bad_prose) * 2 >= max(1, prose_total):
        out.append(finding("numbers", "block", "figures_untraceable", f"{len(bad_prose)} of {prose_total} figures in the answer's prose cannot be traced to a query result or dataset"))
    return out


def build_pool(ctx: Dict[str, Any]) -> ValuePool:
    pool = ValuePool()
    for r in ctx.get("results") or []:
        if r and r.get("columns") is not None and r.get("status", "OK") == "OK":
            pool.add_rows(r.get("columns") or [], r.get("rows") or [], r.get("row_count"), tag=("query", r.get("query_id")) if r.get("query_id") is not None else None)
    for d in (ctx.get("datasets") or [])[:8]:
        if d.get("path"):
            pool.add_dataset(str(d["path"]), tag=("dataset", d.get("name")))
    return pool


# --------------------------------------------------------------------------- #
# Contract critic
# --------------------------------------------------------------------------- #

_FILE_NAME = re.compile(r"\b([\w\-]+\.(?:xlsx|csv|pdf|docx|html|png|jpg|svg|sql|md|json|txt|zip))\b", re.I)


def contract_critic(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .request import curation
    out: List[Dict[str, Any]] = []
    answer = str(ctx.get("answer") or "")
    low = answer.lower()
    work = ctx.get("work") or {}
    asks = work.get("asks") or []
    if len(asks) > 1:
        for a in asks:
            head = curation.HEADINGS.get(a.get("kind"), "").lower()
            if head and head not in low and not re.search(rf"\b(ask|section)\s*{a['n']}\b|^\s*#+\s*{a['n']}[.)]", low, re.M):
                out.append(finding("contract", "info", "ask_heading_missing", f"no section for ask {a['n']} ({a.get('kind')}) is recognisable in the answer", ask=a.get("n")))
    mode = (ctx.get("understanding") or {}).get("mode")
    if mode in ("inferred", "ambiguous", "unclear") and answer.strip() and not re.search(r"reading this as|understood as|i read this|i take this|interpreting this", low):
        out.append(finding("contract", "info", "reading_missing", "a generic request should start with how it was read (\"Reading this as: …\")"))
    if ctx.get("no_questions") and answer.strip() and "assumption" not in low and (ctx.get("sqls") or ctx.get("charts") or ctx.get("files")):
        out.append(finding("contract", "info", "assumptions_missing", "NO QUESTIONS was set: the assumptions taken should be listed"))
    if any(q.get("truncated") for q in ctx.get("sqls") or []) and not re.search(r"capped|truncat|first \d|sample|limited to|row cap|\bcap\b|top \d", low):
        out.append(finding("contract", "warn", "truncation_unmentioned", "a query hit the row cap but the answer does not say that its figures come from a capped result"))
    produced = {str(f.get("file_name") or "").lower() for f in ctx.get("files") or [] if isinstance(f, dict)} | {str(u).lower() for u in ctx.get("uploads") or []}
    if any(isinstance(f, dict) and not f.get("file_name") for f in ctx.get("files") or []):
        produced.add("*")                                   # a file whose name is unknown here: do not call any mentioned file missing
    for name in dict.fromkeys(n.lower() for n in _FILE_NAME.findall(answer)):
        if "*" not in produced and name not in produced and not any(name == p.split("/")[-1] for p in produced) and not name.endswith((".sql", ".md", ".json", ".txt")):
            out.append(finding("contract", "warn", "file_mentioned_missing", f"the answer mentions {name} but no such file was produced in this run"))
    for f in ctx.get("files") or []:
        if isinstance(f, dict) and f.get("size_bytes") == 0:
            out.append(finding("contract", "block", "empty_file", f"{f.get('file_name')} was produced empty (0 bytes)"))
    for r in ctx.get("reports") or []:
        if isinstance(r, dict) and r.get("errors"):
            out.append(finding("contract", "block", "document_errors", f"document '{r.get('title')}' built with errors: {'; '.join(str(e) for e in r['errors'][:2])}"))
    if len(answer.strip()) < 40 and not (ctx.get("charts") or ctx.get("files") or ctx.get("dashboards") or ctx.get("reports")) and not ctx.get("stopped"):
        out.append(finding("contract", "warn", "answer_too_short", "the answer is a few words and nothing was produced"))
    aud = ctx.get("audit") or {}
    for r in aud.get("missing") or []:
        out.append(finding("contract", "warn", "ask_missing", f"ask {r['ask']} ({r.get('kind')}) was not delivered: {'; '.join(r.get('why') or [])}", ask=r.get("ask")))
    return out


def file_claim_critic(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The answer's claims about a file of this run against what the file really holds (its manifest, read back from the stored bytes): a chart or a
    sheet that is claimed and does not exist is blocking; 'N sheets' / 'N charts' that are off is a warning. Engine-independent: ctx needs only
    `answer` and `files` ([{file_name, manifest}])."""
    from . import manifest as _manifest
    out = _manifest.claim_findings(str(ctx.get("answer") or ""), [f for f in ctx.get("files") or [] if isinstance(f, dict)])
    for f in ctx.get("files") or []:                                  # what the tool already warned about and the answer does not pass on
        m = f.get("manifest") if isinstance(f, dict) else None
        if isinstance(m, dict) and m.get("charts_requested") and int(m.get("charts_written") or 0) < int(m["charts_requested"]) \
                and not re.search(r"chart[^.\n]{0,80}\b(not|missing|could not|couldn't|no)\b|\b(not|missing|could not|couldn't|no)\b[^.\n]{0,80}chart", str(ctx.get("answer") or ""), re.I):
            out.append(finding("contract", "warn", "file_charts_dropped", f"{f.get('file_name')}: {m['charts_requested']} charts were requested and {m.get('charts_written') or 0} were written; the answer does not say so"))
    return out


# --------------------------------------------------------------------------- #
# Visual critic
# --------------------------------------------------------------------------- #

_DATEISH = re.compile(r"^(\d{4}-\d{2}|\d{4}-W\d{2}|\d{4}Q[1-4]|Q[1-4]\s?\d{4}|\d{1,2}/\d{4}|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s?\d{2,4})", re.I)


_PERIOD_TOKEN = re.compile(r"\b(?:Q[1-4]|FY ?\d{2,4}|(?:19|20)\d{2}|H[12])\b", re.I)
_TOP_N = re.compile(r"\btop[ -](\d{1,3})\b", re.I)


def _title_findings(title: str, kind: str, labels: Sequence[Any], series: Sequence[Any]) -> List[Dict[str, Any]]:
    """A chart whose title promises something its data does not show: a period (Q2, FY25, 2026) named in the title but absent from every label and series name
    while other periods are present, or 'Top N' with more than N bars."""
    out: List[Dict[str, Any]] = []
    if not title:
        return out
    pool = " ".join([str(l) for l in labels] + [str(s.get("name") or "") for s in series if isinstance(s, dict)])
    have = {m.upper().replace(" ", "") for m in _PERIOD_TOKEN.findall(pool)}
    for tok in {m.upper().replace(" ", "") for m in _PERIOD_TOKEN.findall(title)}:
        if have and tok not in have:
            out.append(finding("visual", "warn", "title_period_missing", f"'{title}': the title names {tok} but the labels and series show {', '.join(sorted(have)[:4])}; the title and the data disagree"))
    m = _TOP_N.search(title)
    if m and kind not in ("pie", "doughnut") and labels and len(labels) > int(m.group(1)):
        out.append(finding("visual", "warn", "title_top_n", f"'{title}': the title says top {m.group(1)} but the chart has {len(labels)} categories"))
    return out


def visual_critic(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, spec in enumerate(ctx.get("charts") or []):
        if not isinstance(spec, dict):
            continue
        t = str(spec.get("type") or "bar")
        labels = spec.get("labels") or []
        series = spec.get("series") or []
        title = spec.get("title") or f"chart {i + 1}"
        if t in ("pie", "doughnut") and labels and sum(1 for l in labels if _DATEISH.match(str(l))) >= max(2, len(labels) // 2):
            out.append(finding("visual", "warn", "pie_over_time", f"'{title}': a {t} chart over time periods; a line or bar chart shows the trend"))
        if t in ("pie", "doughnut") and len(labels) > 12:
            out.append(finding("visual", "warn", "pie_too_many_slices", f"'{title}': {len(labels)} slices in a {t}; group the tail into 'Other' or use a horizontal bar"))
        for s in series:
            vals = s.get("values") if isinstance(s, dict) else None
            if isinstance(vals, list) and vals and all(v in (None, 0, 0.0) for v in vals):
                out.append(finding("visual", "warn", "empty_series", f"'{title}': series '{s.get('name') or '?'}' is all zero / empty"))
            if isinstance(vals, list) and labels and len(vals) != len(labels) and t not in ("scatter", "heatmap", "sankey", "treemap", "sunburst", "gauge", "custom", "boxplot", "candlestick"):
                out.append(finding("visual", "block", "chart_data_mismatch", f"'{title}': {len(labels)} labels but {len(vals)} values in series '{s.get('name') or '?'}'"))
        out.extend(_title_findings(title, t, labels, series))
        if t in ("line", "area") and len(series) > 8:
            out.append(finding("visual", "info", "too_many_lines", f"'{title}': {len(series)} lines; the reader cannot follow more than ~6"))
    for d in ctx.get("dashboards") or []:
        w = d.get("warnings") or [] if isinstance(d, dict) else []
        if w:
            out.append(finding("visual", "info", "dashboard_warnings", f"dashboard '{d.get('title') or ''}': {len(w)} build warning{'s' if len(w) != 1 else ''}: {'; '.join(str(x) for x in w[:2])}"))
    for r in ctx.get("reports") or []:
        qa = r.get("qa") if isinstance(r, dict) else None
        if isinstance(qa, dict) and qa.get("issues"):
            out.append(finding("visual", "info", "document_qa", f"document '{r.get('title') or ''}': {len(qa['issues'])} QA issue{'s' if len(qa['issues']) != 1 else ''}"))
    return out


# --------------------------------------------------------------------------- #
# All deterministic critics, and the summary
# --------------------------------------------------------------------------- #

def rca_critic(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A root-cause analysis that received its checklist of source tables (etl_rca_pack) must have queried each readable one, or say it could not. An answer that
    stops at 'the cause lies upstream' while a readable source table was never looked at is the failure this catches (seen in three real runs)."""
    todo = [str(t) for t in ctx.get("rca_checklist") or [] if t]
    if not todo:
        return []
    ran = " \n ".join(str(q.get("sql") or "").upper() for q in ctx.get("sqls") or [] if isinstance(q, dict) and str(q.get("status") or "OK").upper() == "OK")
    answer = str(ctx.get("answer") or "")
    missed = []
    for t in todo:
        name = t.split(".")[-1].upper()
        if re.search(r"(?<![A-Z0-9_$#])" + re.escape(name) + r"(?![A-Z0-9_$#])", ran):
            continue
        m = re.search(re.escape(name), answer, re.I)
        near = answer[max(0, m.start() - 160): m.end() + 200] if m else ""
        if re.search(r"not readable|could not (?:be )?(?:read|quer)|cannot (?:be )?(?:read|quer)|no access|not allowed|not permitted|refused|timed out", near, re.I):
            continue
        missed.append(t)
    if not missed:
        return []
    return [finding("rca", "block", "rca_hop_unchecked",
                    "the root-cause analysis did not query these source tables from its checklist: " + ", ".join(missed[:8]) +
                    ". Run the same measure on each by the business date (or say that it could not be read), then name the furthest-upstream table where the symptom appears")]


def run_deterministic(ctx: Dict[str, Any], pool: Optional[ValuePool] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for fn in (lambda c: number_critic(c, pool), sql_critic, contract_critic, file_claim_critic, visual_critic, rca_critic):      # v7.5: numbers first -- they tell the SQL critic which queries fed the answer
        try:
            out.extend(fn(ctx))
        except Exception as exc:  # noqa: BLE001
            log.info("critic failed: %s", exc)
    return dedupe(out)


def dedupe(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Set[Tuple[str, str, Optional[int], Optional[int]]] = set()
    out = []
    for f in findings:
        key = (f["critic"], f["code"], f.get("ask"), f.get("sql_index"))
        if f["code"] in ("number_unsupported", "file_mentioned_missing", "advice", "empty_file") or str(f["code"]).startswith("file_"):
            key = key + (f["text"],)  # type: ignore[assignment]
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    out.sort(key=lambda f: -SEVERITY_RANK.get(f["severity"], 0))
    return out[:40]


def counts(findings: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Per-critic ISSUE counts (block + warn; v7.5: an info note is not an issue and costs nothing in the grade), the
    severity totals, and the model critic's blocks apart ("model_block": they weigh through its score, not as a hard
    block -- it reads six rows per query and cannot see what the deterministic critics see)."""
    c = {"sql": 0, "numbers": 0, "contract": 0, "visual": 0, "model": 0, "block": 0, "warn": 0, "info": 0, "model_block": 0, "notes": 0}
    for f in findings:
        if f.get("fixed") or f.get("disputed"):
            continue
        sev = f["severity"]
        if sev == "info":
            c["info"] += 1
            c["notes"] += 1
            continue
        c[f["critic"]] = c.get(f["critic"], 0) + 1
        if sev == "block" and f["critic"] == "model":
            c["model_block"] += 1
        else:
            c[sev] = c.get(sev, 0) + 1
    return c


def summary_line(findings: Iterable[Dict[str, Any]]) -> str:
    c = counts(findings)
    parts = []
    if c["block"]:
        parts.append(f"{c['block']} blocking")
    if c["warn"]:
        parts.append(f"{c['warn']} warning{'s' if c['warn'] != 1 else ''}")
    if c["info"]:
        parts.append(f"{c['info']} note{'s' if c['info'] != 1 else ''}")
    return "Critique: " + (", ".join(parts) if parts else "no findings")


def repair_prompt(findings: List[Dict[str, Any]]) -> str:
    todo = [f for f in findings if f["severity"] == "block" and not f.get("fixed")]
    lines = ["## Repair (critique layer): the answer you just gave has findings that must be fixed before it is shown. The session is resumed: datasets, documents and plans are still there -- do not redo discovery, do not re-ask.",
             "Fix these, in order:"]
    for f in todo:
        lines.append(f"- [{f['critic']}] {f['text']}")
    warns = [f for f in findings if f["severity"] == "warn" and not f.get("fixed")][:6]
    if warns:
        lines.append("Also worth fixing if quick:")
        for f in warns:
            lines.append(f"- [{f['critic']}] {f['text']}")
    lines.append("For an unsupported figure: re-derive it from a query or a dataset (analyze), or remove it and say what you do know. "
                 "For an empty file or a document with errors: rebuild it. Then write the corrected answer in full (it replaces the previous one); "
                 "end with one line 'Repaired: ...' naming what changed.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Model critic (prompt + parsing; the subprocess lives in claude_runner.run_critic)
# --------------------------------------------------------------------------- #

CRITIC_SYSTEM = ("You are the critique layer of a data-analysis tool. You read ONLY what is given: the question, the brief's asks and constraints, "
                 "the decisions in force, the SQL statements that ran (with their result summaries) and the answer text. You have no tools and must not "
                 "invent data. Judge: (1) does the answer answer the question asked, every ask; (2) does every claim and figure rest on a query result "
                 "shown here; (3) are caveats stated (row caps, assumptions, stale data, tables not found); (4) are the decisions respected. "
                 "Reply with ONE JSON object and nothing else: {\"score\": 0..1, \"findings\": [{\"severity\": \"info|warn|block\", \"code\": \"short_snake_case\", "
                 "\"text\": \"one sentence, specific, quoting the claim\", \"ask\": <ask number or null>}]}. Use block only for a claim that contradicts "
                 "or is unsupported by the results, or an ask not answered at all. Empty findings and score 1.0 when the answer is sound.")


def critic_prompt(ctx: Dict[str, Any]) -> str:
    parts = [f"QUESTION:\n{ctx.get('question') or ''}", ""]
    work = ctx.get("work") or {}
    if work.get("asks"):
        parts.append("ASKS:\n" + "\n".join(f"- ask {a['n']} [{a.get('kind')}]: {a.get('text', '')}" for a in work["asks"]))
    cons = ctx.get("constraints") or {}
    cbits = {k: v for k, v in cons.items() if v and k in ("time_window", "dates_mentioned", "top_n", "formats", "chart_types", "no_questions", "columns_named", "tables_named")}
    if cbits:
        parts.append("CONSTRAINTS: " + json.dumps(cbits))
    decs = [d for d in ctx.get("decisions") or [] if not d.get("stale")]
    if decs:
        parts.append("DECISIONS IN FORCE:\n" + "\n".join(f"- {d['k']}: {d['v']}" for d in decs[:12]))
    sqls = ctx.get("sqls") or []
    results = {r.get("query_id"): r for r in ctx.get("results") or [] if r}
    if sqls:
        parts.append("QUERIES THAT RAN:")
        for i, q in enumerate(sqls[:12]):
            r = results.get(q.get("query_id")) or {}
            head = f"[{i + 1}] status={q.get('status')} rows={q.get('row_count')}{' (capped)' if q.get('truncated') else ''}"
            parts.append(head + "\n" + re.sub(r"\s+", " ", str(q.get("sql") or ""))[:700])
            if r.get("columns"):
                parts.append("    columns: " + ", ".join(str(c) for c in r["columns"][:20]))
                rows = r.get("rows") or []
                # v7.5: a small result is shown whole (the critic used to see six rows and call row seven "unsupported");
                # a large one shows its first rows plus the per-column totals, and says so
                shown = rows if len(rows) <= 50 else rows[:6]
                for row in shown:
                    parts.append("    " + json.dumps([_js(x) for x in row[:20]], default=str)[:300])
                if len(rows) > 50:
                    totals = []
                    for ci, col in enumerate(r["columns"][:20]):
                        vals = [_num(x[ci]) for x in rows if ci < len(x)]
                        vals = [v for v in vals if v is not None]
                        if vals:
                            totals.append(f"{col}: sum {sum(vals):,.2f}, min {min(vals):,.2f}, max {max(vals):,.2f}")
                    parts.append(f"    ... {len(rows) - 6} more rows not shown (figures from them are NOT unsupported; the deterministic number critic checks every row). " + ("Column totals: " + "; ".join(totals[:8]) if totals else ""))
    if ctx.get("datasets"):
        parts.append("DATASETS: " + ", ".join(f"{d.get('name')} ({d.get('rows')} rows)" for d in ctx["datasets"][:10]))
    arts = []
    if ctx.get("charts"):
        arts.append(f"{len(ctx['charts'])} chart(s): " + "; ".join(str(c.get('title') or c.get('type')) for c in ctx["charts"][:6]))
    if ctx.get("files"):
        arts.append("files: " + ", ".join(str(f.get("file_name")) for f in ctx["files"][:8]))
    if ctx.get("dashboards"):
        arts.append(f"{len(ctx['dashboards'])} dashboard(s)")
    if ctx.get("reports"):
        arts.append(f"{len(ctx['reports'])} document(s)")
    if arts:
        parts.append("PRODUCED: " + " | ".join(arts))
    parts.append("ANSWER:\n" + str(ctx.get("answer") or "")[:9000])
    return "\n\n".join(parts)


def _js(v: Any) -> Any:
    if isinstance(v, (int, float, str)) or v is None:
        return v
    return str(v)


def parse_critic_output(text: str) -> Optional[Dict[str, Any]]:
    """The model's JSON, tolerant of fences and prose around it. None when nothing usable came back."""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        try:
            data = json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    try:
        score = float(data.get("score", 1.0))
    except (TypeError, ValueError):
        score = 1.0
    score = max(0.0, min(1.0, score))
    out = []
    for f in (data.get("findings") or [])[:12]:
        if not isinstance(f, dict) or not f.get("text"):
            continue
        sev = str(f.get("severity") or "warn").lower()
        if sev not in SEVERITY_RANK:
            sev = "warn"
        ask = f.get("ask")
        out.append(finding("model", sev, re.sub(r"[^a-z0-9_]", "_", str(f.get("code") or "model_finding").lower())[:40], str(f["text"]), ask=int(ask) if isinstance(ask, int) else None))
    return {"score": score, "findings": out}


def mark_fixed(findings: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """After a repair: a finding that no longer appears is marked fixed; new ones are added."""
    keys_after = {(f["critic"], f["code"], f.get("ask"), f.get("sql_index"), f["text"][:60]) for f in after}
    out = []
    for f in findings:
        k = (f["critic"], f["code"], f.get("ask"), f.get("sql_index"), f["text"][:60])
        out.append({**f, "fixed": k not in keys_after and f["critic"] != "model"})
    known = {(f["critic"], f["code"], f.get("ask"), f.get("sql_index"), f["text"][:60]) for f in findings}
    for f in after:
        k = (f["critic"], f["code"], f.get("ask"), f.get("sql_index"), f["text"][:60])
        if k not in known:
            out.append(f)
    return out
