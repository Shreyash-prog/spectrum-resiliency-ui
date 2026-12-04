"""
Lossless structural parser for EH ``CONFIG_JSON.dq_sql``.

Replaces the token-name guessing in ``dq_sql_inferrer`` (which emitted
rule ids that do not exist in validation_rules.yaml and silently returned
nothing for most production SQL). The approach here is:

1. Mask string literals and comments so keyword scanning never trips over
   text such as ``'... is NULL|'``.
2. Walk every outermost ``CASE ... END`` block and keep the ones whose
   ``THEN`` literal ends with ``|`` -- those are DQ checks. Blocks before
   ``AS ERROR_CODE`` are codes, blocks before ``AS ERROR_MSG`` are messages;
   the two lists are paired by predicate.
3. Every rule in validation_rules.yaml is compiled into a regex from its
   ``sql_check`` template. A predicate is typed only when re-rendering the
   matched rule reproduces the original predicate; otherwise it becomes a
   ``CUSTOM_EXPRESSION`` holding the original text verbatim. Either way the
   error code/message are preserved, so parse -> regenerate never loses
   information. New rules added to the YAML are recognised automatically.
4. The surrounding structure (outer alias, source alias, source table,
   window column, extra WHERE predicates) is captured so regeneration can
   reproduce the same query shape.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings

_IDENT = r"[A-Z][A-Z0-9_$#]*"
_NUM = r"-?\d+(?:\.\d+)?"


# --------------------------------------------------------------- masking

def _mask(sql: str) -> Tuple[str, str]:
    """Return (clean, masked).

    ``clean`` is the SQL with comments replaced by spaces (same length).
    ``masked`` additionally replaces the *contents* of string literals with
    ``_`` so regex scans on it only ever see SQL syntax. Index positions are
    identical across sql / clean / masked.
    """
    out_clean: List[str] = []
    out_mask: List[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out_clean.append(ch)
            out_mask.append(ch)
            i += 1
            while i < n:
                if sql[i] == "'" and i + 1 < n and sql[i + 1] == "'":
                    out_clean.append("''")
                    out_mask.append("__")
                    i += 2
                    continue
                if sql[i] == "'":
                    break
                out_clean.append(sql[i])
                out_mask.append("_" if sql[i] not in "\n" else "\n")
                i += 1
            if i < n:
                out_clean.append("'")
                out_mask.append("'")
                i += 1
            continue
        if ch == "/" and sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out_clean.append(" " * (end - i))
            out_mask.append(" " * (end - i))
            i = end
            continue
        if ch == "-" and sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end < 0 else end
            out_clean.append(" " * (end - i))
            out_mask.append(" " * (end - i))
            i = end
            continue
        out_clean.append(ch)
        out_mask.append(ch)
        i += 1
    return "".join(out_clean), "".join(out_mask)


def _unquote(lit: str) -> str:
    lit = lit.strip()
    if len(lit) >= 2 and lit[0] == "'" and lit[-1] == "'":
        return lit[1:-1].replace("''", "'")
    return lit


def normalize(expr: str, strip_alias: Optional[str] = None) -> str:
    """Canonical form for comparing two predicates.

    Upper-cases everything outside literals, collapses whitespace, removes
    spaces around punctuation, maps ``!=`` to ``<>``, strips the source
    alias prefix and one level of redundant wrapping parentheses.
    """
    clean, masked = _mask(expr or "")
    parts: List[str] = []
    i = 0
    for m in re.finditer(r"'[^']*'", masked):
        parts.append(clean[i:m.start()].upper())
        parts.append(clean[m.start():m.end()])
        i = m.end()
    parts.append(clean[i:].upper())
    s = "".join(parts)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*([(),=<>!|+*/])\s*", r"\1", s)
    s = s.replace("!=", "<>")
    if strip_alias:
        s = re.sub(rf"(?<![A-Z0-9_$#.]){re.escape(strip_alias.upper())}\.", "", s)
    while s.startswith("(") and _balanced_wrap(s):
        s = s[1:-1]
    return s


def _balanced_wrap(s: str) -> bool:
    """True when s is '(...)' and the first paren closes at the very end."""
    if not (s.startswith("(") and s.endswith(")")):
        return False
    depth = 0
    in_q = False
    for idx, ch in enumerate(s):
        if ch == "'":
            in_q = not in_q
        if in_q:
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and idx != len(s) - 1:
                return False
    return depth == 0


# --------------------------------------------------------------- CASE blocks

def _case_blocks(masked: str) -> List[Tuple[int, int]]:
    """(start, end) spans of every outermost CASE ... END block."""
    spans: List[Tuple[int, int]] = []
    depth = 0
    start = -1
    for m in re.finditer(r"\b(CASE|END)\b", masked, re.I):
        word = m.group(1).upper()
        if word == "CASE":
            if depth == 0:
                start = m.start()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0:
                spans.append((start, m.end()))
    return spans


def _split_case(clean: str, masked: str, start: int, end: int) -> Optional[Tuple[str, str]]:
    """Return (predicate, then_literal) for a single-WHEN CASE block."""
    body_m = masked[start:end]
    # positions of top-level WHEN / THEN / ELSE inside this block
    depth = 0
    case_depth = 0
    marks: List[Tuple[str, int, int]] = []
    for m in re.finditer(r"\(|\)|\b(CASE|END|WHEN|THEN|ELSE)\b", body_m, re.I):
        tok = m.group(0).upper()
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        elif tok == "CASE":
            case_depth += 1
        elif tok == "END":
            case_depth -= 1
        elif depth == 0 and case_depth == 1:
            marks.append((tok, m.start(), m.end()))
    whens = [mk for mk in marks if mk[0] == "WHEN"]
    thens = [mk for mk in marks if mk[0] == "THEN"]
    if len(whens) != 1 or len(thens) != 1:
        return None
    elses = [mk for mk in marks if mk[0] == "ELSE"]
    pred = clean[start + whens[0][2]: start + thens[0][1]].strip()
    then_end = start + (elses[0][1] if elses else len(body_m) - 3)
    then_val = clean[start + thens[0][2]: then_end].strip()
    if elses:
        else_val = clean[start + elses[0][2]: end - 3].strip().upper()
        if else_val not in ("NULL", "''"):
            return None
    if not (then_val.startswith("'") and then_val.endswith("'")):
        return None
    return pred, _unquote(then_val)


# --------------------------------------------------------------- rule templates

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _compile_rule(rule_def: Dict[str, Any]) -> Optional[Tuple[re.Pattern, List[str]]]:
    """Compile a validation_rules.yaml ``sql_check`` into a regex over
    normalized predicates. Returns (pattern, ordered placeholder names)."""
    tmpl = rule_def.get("sql_check") or ""
    if not tmpl or "{expression}" in tmpl:
        return None
    # Templates double braces for literal regex quantifiers ({{2,}}); the
    # generator .format()s them, so collapse them the same way first.
    sentinels: Dict[str, str] = {}
    order: List[str] = []

    def _sub(m: re.Match) -> str:
        name = m.group(1)
        key = f"QQ{len(sentinels)}QQ"
        sentinels[key] = name
        return key

    work = tmpl.replace("{{", "\x01").replace("}}", "\x02")
    work = _PLACEHOLDER.sub(_sub, work)
    work = work.replace("\x01", "{").replace("\x02", "}")
    # alias is stripped during normalization -> drop "QQnQQ." alias prefixes
    alias_keys = [k for k, v in sentinels.items() if v == "alias"]
    for k in alias_keys:
        work = work.replace(k + ".", "")
    norm = normalize(work)
    pattern = re.escape(norm)
    seen: Dict[str, int] = {}
    for key, name in sentinels.items():
        if name == "alias":
            continue
        esc = re.escape(key.upper())
        if esc not in pattern:
            continue
        if name in seen:
            group = f"(?P={name})"
        else:
            seen[name] = 1
            order.append(name)
            if name in ("column", "column_b", "ref_schema", "ref_table", "ref_column"):
                body = _IDENT
            elif name in ("min", "max", "length", "precision", "scale"):
                body = _NUM
            elif name in ("min_date", "max_date"):
                body = r"\d{4}-\d{2}-\d{2}"
            elif name == "columns_qualified":
                body = rf"{_IDENT}(?:,{_IDENT})*"
            elif name == "values":
                body = r".+?"
            elif name == "regex":
                body = r".*?"
            else:
                body = r".+?"
            group = f"(?P<{name}>{body})"
        pattern = pattern.replace(esc, group, 1)
        pattern = pattern.replace(esc, f"(?P={name})")
    try:
        return re.compile("^" + pattern + "$"), order
    except re.error:
        return None


def _parse_values(raw: str) -> List[Any]:
    vals: List[Any] = []
    buf = ""
    in_q = False
    for ch in raw + ",":
        if ch == "'":
            in_q = not in_q
            buf += ch
            continue
        if ch == "," and not in_q:
            tok = buf.strip()
            buf = ""
            if not tok:
                continue
            if tok.startswith("'"):
                vals.append(_unquote(tok))
            else:
                try:
                    vals.append(int(tok))
                except ValueError:
                    try:
                        vals.append(float(tok))
                    except ValueError:
                        vals.append(tok)
            continue
        buf += ch
    return vals


def _num(v: str) -> Any:
    try:
        return int(v)
    except ValueError:
        return float(v)


def _rule_from_match(rule_def: Dict[str, Any], gd: Dict[str, str]) -> Dict[str, Any]:
    rule: Dict[str, Any] = {"rule_id": rule_def["id"]}
    for name, val in gd.items():
        if val is None:
            continue
        if name == "columns_qualified":
            rule["columns"] = [c for c in val.split(",") if c]
        elif name == "values":
            rule["values"] = _parse_values(val)
        elif name in ("min", "max", "length", "precision", "scale"):
            rule[name] = _num(val)
        else:
            rule[name] = val
    return rule


def _code_prefix(rule_def: Dict[str, Any]) -> str:
    tmpl = str(rule_def.get("error_code") or "")
    return tmpl.split("{", 1)[0].upper()


_COMPILED: Dict[str, Any] = {"key": None, "rules": []}


def _compiled_rules() -> List[Tuple[Dict[str, Any], re.Pattern, List[str]]]:
    defs = settings.validation_rules
    key = id(defs)
    if _COMPILED["key"] != key:
        out = []
        for rd in defs:
            if rd.get("resolves_to_target_type"):
                continue
            comp = _compile_rule(rd)
            if comp:
                out.append((rd, comp[0], comp[1]))
        _COMPILED.update({"key": key, "rules": out})
    return _COMPILED["rules"]


def classify_predicate(pred: str, alias: str, code: str, msg: Optional[str]) -> Dict[str, Any]:
    """Map one (predicate, code, msg) triple to a rule dict (lossless)."""
    from .dq_sql_generator import _render_rule

    target = normalize(pred, strip_alias=alias)
    candidates: List[Dict[str, Any]] = []
    for rd, pattern, _order in _compiled_rules():
        m = pattern.match(target)
        if not m:
            continue
        rule = _rule_from_match(rd, m.groupdict())
        try:
            rendered, _c, _m = _render_rule(rule, rd, alias)
        except Exception:                                   # noqa: BLE001
            continue
        if normalize(rendered, strip_alias=alias) != target:
            continue
        candidates.append((rd, rule))  # type: ignore[arg-type]

    chosen = None
    if candidates:
        code_u = (code or "").upper()
        for rd, rule in candidates:                         # type: ignore[misc]
            prefix = _code_prefix(rd)
            if prefix and code_u.startswith(prefix):
                chosen = rule
                break
        if chosen is None:
            chosen = candidates[0][1]                       # type: ignore[index]
        chosen["error_code"] = code
        if msg is not None:
            chosen["error_msg"] = msg
        chosen["_match"] = "typed"
    else:
        chosen = {
            "rule_id": "CUSTOM_EXPRESSION",
            "expression": " ".join(pred.split()),
            "error_code": code,
            "error_msg": msg if msg is not None else code,
            "_match": "custom",
        }
    chosen["_inferred"] = True
    return chosen


# --------------------------------------------------------------- structure

def _top_level_and(clean: str, masked: str) -> List[str]:
    parts: List[str] = []
    depth = 0
    last = 0
    for m in re.finditer(r"\(|\)|\bAND\b|\bBETWEEN\b", masked, re.I):
        tok = m.group(0).upper()
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        elif tok == "AND" and depth == 0:
            parts.append(clean[last:m.start()].strip())
            last = m.end()
    parts.append(clean[last:].strip())
    return [p for p in parts if p]


def _structure(sql: str, clean: str, masked: str, code_mark: int, msg_mark: int) -> Dict[str, Any]:
    st: Dict[str, Any] = {
        "outer_alias": None, "src_alias": None, "source_schema": None,
        "source_table": None, "window_column": None, "extra_where": None,
        "has_cte": bool(re.match(r"\s*WITH\b", masked, re.I)),
    }
    m = re.match(r"\s*SELECT\s+([A-Za-z][\w$#]*)\.\*\s*,", masked, re.I)
    if m:
        st["outer_alias"] = m.group(1).upper()
    head = masked[:code_mark] if code_mark > 0 else masked
    inner = list(re.finditer(r"\(\s*SELECT\s+([A-Za-z][\w$#]*)\.\*\s*,", head, re.I))
    if inner:
        st["src_alias"] = inner[-1].group(1).upper()
    tail_start = msg_mark if msg_mark > 0 else code_mark
    if tail_start > 0:
        tail_m = masked[tail_start:]
        tail_c = clean[tail_start:]
        fm = re.search(
            r"\bFROM\s+(?:([A-Za-z][\w$#]*)\.)?([A-Za-z][\w$#]*)(?:\s+(?:AS\s+)?([A-Za-z][\w$#]*))?\s+WHERE\s+",
            tail_m, re.I)
        if fm:
            st["source_schema"] = (fm.group(1) or "").upper() or None
            st["source_table"] = fm.group(2).upper()
            if fm.group(3) and fm.group(3).upper() not in ("WHERE",):
                if not st["src_alias"]:
                    st["src_alias"] = fm.group(3).upper()
            where_m = tail_m[fm.end():]
            where_c = tail_c[fm.end():]
            close = re.search(r"\)\s*([A-Za-z][\w$#]*)\s*;?\s*$", where_m)
            if close:
                where_m, where_c = where_m[:close.start()], where_c[:close.start()]
                if close.group(1).upper() != (st["outer_alias"] or close.group(1).upper()):
                    st["outer_alias_mismatch"] = close.group(1).upper()
            preds = _top_level_and(where_c, _mask(where_c)[1])
            extras: List[str] = []
            alias = st["src_alias"] or ""
            for p in preds:
                np = normalize(p, strip_alias=alias)
                wm = re.match(rf"^({_IDENT})>=:WINDOW_START$", np)
                if wm:
                    st["window_column"] = wm.group(1)
                    continue
                wm = re.match(rf"^({_IDENT})<:WINDOW_END$", np)
                if wm:
                    st["window_column"] = st["window_column"] or wm.group(1)
                    continue
                extras.append(" ".join(p.split()))
            if extras:
                st["extra_where"] = " AND ".join(extras)
    return st


# --------------------------------------------------------------- public API

def parse_dq_sql(sql: str, check_roundtrip: bool = True) -> Dict[str, Any]:
    """Parse a dq_sql string. Never raises."""
    result: Dict[str, Any] = {
        "ok": False, "canonical": False, "structure": {}, "rules": [],
        "warnings": [], "roundtrip": "none",
        "stats": {"checks": 0, "typed": 0, "custom": 0},
    }
    if not sql or not isinstance(sql, str) or not sql.strip():
        result["warnings"].append("dq_sql is empty")
        return result
    try:
        clean, masked = _mask(sql)
        code_m = re.search(r"\bAS\s+ERROR_CODE\b", masked, re.I)
        msg_m = re.search(r"\bAS\s+ERROR_MSG\b", masked, re.I)
        code_mark = code_m.start() if code_m else -1
        msg_mark = msg_m.start() if msg_m else -1

        codes: List[Tuple[str, str]] = []
        msgs: List[Tuple[str, str]] = []
        for s, e in _case_blocks(masked):
            parsed = _split_case(clean, masked, s, e)
            if not parsed:
                continue
            pred, lit = parsed
            if not lit.endswith("|"):
                continue                          # DQ_STATUS 'F'/'S' etc.
            lit = lit[:-1]
            if code_mark >= 0 and s < code_mark:
                codes.append((pred, lit))
            elif msg_mark >= 0 and s < msg_mark:
                msgs.append((pred, lit))

        st = _structure(sql, clean, masked, code_mark, msg_mark)
        result["structure"] = st
        alias = st.get("src_alias") or ""

        pool: Dict[str, List[str]] = {}
        for pred, msg in msgs:
            pool.setdefault(normalize(pred, alias), []).append(msg)
        unpaired_msgs = 0
        for idx, (pred, code) in enumerate(codes):
            key = normalize(pred, alias)
            msg: Optional[str] = None
            if pool.get(key):
                msg = pool[key].pop(0)
            elif idx < len(msgs):
                msg = msgs[idx][1]
                unpaired_msgs += 1
            rule = classify_predicate(pred, alias, code, msg)
            result["rules"].append(rule)
        if unpaired_msgs:
            result["warnings"].append(
                f"{unpaired_msgs} ERROR_MSG branch(es) use a different predicate than their ERROR_CODE branch; paired by position")
        if len(msgs) != len(codes):
            result["warnings"].append(
                f"ERROR_CODE has {len(codes)} checks but ERROR_MSG has {len(msgs)}")

        typed = sum(1 for r in result["rules"] if r.get("_match") == "typed")
        result["stats"] = {"checks": len(codes), "typed": typed, "custom": len(codes) - typed}
        result["canonical"] = bool(
            code_m and msg_m and not st["has_cte"] and st["outer_alias"]
            and st["src_alias"] and st["source_table"] and st["window_column"]
            and "outer_alias_mismatch" not in st
        )
        result["ok"] = bool(codes)
        if not codes:
            result["warnings"].append("No ERROR_CODE CASE branches found")
        if st["has_cte"]:
            result["warnings"].append("SQL uses a WITH (CTE) clause - rules are shown read-only; edit the SQL directly")
        if result["canonical"] and check_roundtrip:
            result["roundtrip"] = _roundtrip(result)
    except Exception as exc:                                   # noqa: BLE001
        result["warnings"].append(f"parser error: {exc}")
    return result


def _signature(parsed: Dict[str, Any]) -> Tuple:
    st = parsed["structure"]
    alias = st.get("src_alias") or ""
    rules = []
    for r in parsed["rules"]:
        rules.append((r.get("rule_id"), r.get("error_code"), r.get("error_msg"),
                      normalize(r.get("expression") or "", alias)))
    return (st.get("source_schema"), st.get("source_table"), st.get("window_column"),
            normalize(st.get("extra_where") or "", alias), tuple(rules))


def _roundtrip(parsed: Dict[str, Any]) -> str:
    """Regenerate SQL from the parse and confirm it parses back identically."""
    try:
        sql2 = regenerate(parsed)
        again = parse_dq_sql(sql2, check_roundtrip=False)
        return "semantic" if _signature(again) == _signature(parsed) else "none"
    except Exception:                                          # noqa: BLE001
        return "none"


def regenerate(parsed: Dict[str, Any]) -> str:
    """Build dq_sql back from a parse result (or edited rules + structure)."""
    from .dq_sql_generator import generate_dq_sql
    st = parsed.get("structure") or {}
    rules = [{k: v for k, v in r.items() if not k.startswith("_")}
             for r in parsed.get("rules") or []]
    return generate_dq_sql(
        source_schema=st.get("source_schema") or "",
        source_table=st.get("source_table") or "",
        src_alias=st.get("src_alias") or "B",
        rules=rules,
        window_column=st.get("window_column") or "SNAPSHOT_DT",
        outer_alias=st.get("outer_alias"),
        extra_where=st.get("extra_where"),
        honor_overrides=True,
    )
