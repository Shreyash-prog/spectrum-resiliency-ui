"""
DQ SQL Reverse Inferrer.

Parses a saved DQ SQL string (from CONFIG_JSON.dq_sql) and reconstructs a
list of structured DQRule dicts. Used to populate the rule-builder UI for
legacy configs that were authored before the structured rules table
existed -- every loaded config can show its rules in the table, the
existing live SQL preview, and the rule cards.

The token grammar this inverts is what `_render_rule()` emits in
dq_sql_generator.py, plus the legacy prefixes that show up in
existing production CONFIG_JSON.dq_sql values:

    (CASE WHEN <predicate> THEN '<token>|' END)

Tokens we recognize and the rule_id they map back to:

    NN_<COL>                       -> NOT_NULL on <COL>
    DUP_<COMPRESSED_COLS>          -> DUPLICATE_CHECK (split via known_columns)
    DT_<COL1>_<OP>_<COL2>          -> DATE_<OP>      (OP in GT/LT/GE/LE/EQ/NE)
    INVALID_<COL>                  -> INVALID_VALUE   (pull values from predicate)
    INV_<COL>                      -> DOMAIN_CHECK    (subkind=INV)
    DM_<COL>(_<VALUES_TOK>)?       -> DOMAIN_CHECK    (subkind=DM)
    DV_<COL>_NOT_IN_<VALUES_TOK>   -> DOMAIN_CHECK    (subkind=DV)
    DOM_<COL>                      -> DOMAIN_CHECK    (subkind=DOM)
    VAL_<COL>_<VALUES_TOK>         -> DOMAIN_CHECK    (subkind=VAL)
    RANGE_<COL>                    -> RANGE_CHECK
    LEN_<COL>(_N)?                 -> LENGTH_CHECK
    MIN_LEN_<COL>(_N)?             -> MIN_LENGTH
    MAX_LEN_<COL>(_N)?             -> MAX_LENGTH
    REGEX_<COL>                    -> REGEX_CHECK
    FK_<COL>                       -> REFERENTIAL_CHECK

Tokens that don't match a known prefix (e.g. 'F'/'S' from the outer
DQ_STATUS check) are silently skipped -- we don't synthesise EXPRESSION
rules for them because false positives would clutter the rule table.

Every returned rule is tagged `_inferred: True` so the UI can render its
"Rules inferred from saved SQL" banner. Domain-family rules also carry a
`_subkind` flag (INV / DM / DV / DOM / VAL) so the rule card can show
provenance even though they all share rule_id DOMAIN_CHECK.

The `_inferred` and `_subkind` fields are stripped by Pydantic on save
(extra fields ignored by default), so the inference path is fully
self-cleaning: once the user saves a config, subsequent loads will not
re-run inference because the rules table will already be populated.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional


# Rule code prefixes that we know how to classify. Tokens that don't start
# with one of these are skipped during inference.
#
# IMPORTANT: order matters for prefix matching -- longer prefixes that
# share a leading substring with a shorter one must come first. For
# example 'MIN_LEN_' must be tested before 'MIN_' if we ever add 'MIN_'.
# Right now no shared-prefix pairs exist in this tuple, but the
# classifier still uses startswith() in this defined order to be safe.
RULE_PREFIXES: tuple = (
    "NN_",
    "DUP_",
    "DT_",
    "INVALID_",
    "INV_",       # legacy domain-family (subkind=INV)
    "DM_",        # legacy domain-family (subkind=DM)
    "DV_",        # legacy domain-family (subkind=DV)
    "DOM_",       # legacy domain-family (subkind=DOM)
    "VAL_",       # legacy domain-family (subkind=VAL)
    "RANGE_",
    "MIN_LEN_",
    "MAX_LEN_",
    "LEN_",
    "REGEX_",
    "FK_",
)


# Match (CASE WHEN <predicate> THEN '<token>|' END). Tolerant of:
#   - Optional leading '(' or whitespace
#   - Optional ELSE NULL clause before END
#   - Both '<token>|' and '<token>' (without trailing pipe)
#   - Predicate may span multiple lines
#
# Limitation: nested CASE WHEN inside a predicate would cause the inner
# THEN/END to match first. DQ predicates don't normally nest, but if they
# ever do we'll see misclassified rules -- the user can edit/delete them.
_CASE_PATTERN = re.compile(
    r"""
    \(?\s*
    CASE\s+WHEN\s+
    (?P<predicate>.+?)
    \s+THEN\s+
    '(?P<token>[A-Z][A-Z0-9_]*?)\|?'
    \s+(?:ELSE\s+NULL\s+)?
    END
    \s*\)?
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)


# --------------------------------------------------------------- helpers

def _split_compressed_token(joined: str, known_columns: List[str]) -> List[str]:
    """
    Given a token like 'SITEID_ACCOUNTNBR_EFFSTARTDT' (where each segment
    has had its underscores stripped -- see `_columns_token` in
    dq_sql_generator.py) and a list of known columns from the source
    table, recover the original column names with their underscores.

    Falls back to a naive split on '_' if no known_columns provided or if
    greedy matching fails -- caller can still treat the result as columns.
    """
    if not joined:
        return []

    if not known_columns:
        # No column metadata -- split on '_' as a best-guess
        return [s for s in joined.split("_") if s]

    # Build map of compressed -> canonical
    compressed_map: Dict[str, str] = {}
    for col in known_columns:
        c = col.upper()
        compressed_map[c.replace("_", "")] = c

    # Greedy match: try longest prefixes first so e.g. 'SITEKEY' beats 'SITE'
    sorted_keys = sorted(compressed_map.keys(), key=len, reverse=True)

    result: List[str] = []
    remaining = joined.upper().replace("_", "")
    while remaining:
        matched = False
        for key in sorted_keys:
            if remaining.startswith(key):
                result.append(compressed_map[key])
                remaining = remaining[len(key):]
                matched = True
                break
        if not matched:
            # Couldn't classify the next chunk -- give up and fall back
            return [s for s in joined.split("_") if s]

    return result


def _expand_compressed(compressed: str, known_columns: List[str]) -> Optional[str]:
    """Find one column whose underscore-stripped name == compressed."""
    if not compressed or not known_columns:
        return None
    target = compressed.upper().replace("_", "")
    for col in known_columns:
        if col.upper().replace("_", "") == target:
            return col.upper()
    return None


def _expand_compressed_or_prefix(compressed: str, known_columns: List[str]) -> Optional[str]:
    """
    Like `_expand_compressed`, but if no exact compressed match exists,
    try a prefix match against the compressed forms of known columns.

    This handles the legacy DT_ truncation convention where date columns
    drop their trailing '_DT' / '_DATE' suffix in the token. For example
    'DT_EFF_START_DT_GT_SNAPSHOT' uses 'SNAPSHOT' to refer to the column
    'SNAPSHOT_DT'. Prefix matching is only used as a fallback so exact
    matches always win.

    Among multiple prefix candidates, the shortest (closest fit) wins
    so 'SNAPSHOT' doesn't accidentally grab 'SNAPSHOT_DT_KEY' if both
    existed.
    """
    exact = _expand_compressed(compressed, known_columns)
    if exact:
        return exact
    if not compressed or not known_columns:
        return None

    target = compressed.upper().replace("_", "")
    candidates: List[str] = []
    for col in known_columns:
        stripped = col.upper().replace("_", "")
        if stripped.startswith(target):
            candidates.append(col.upper())
    if not candidates:
        return None
    candidates.sort(key=len)
    return candidates[0]


def _extract_in_values(predicate: str) -> List[Any]:
    """Pull literal values out of a `NOT IN (a, b, c)` clause if present."""
    m = re.search(r"NOT\s+IN\s*\(\s*([^)]+?)\s*\)", predicate, re.I)
    if not m:
        return []
    raw = m.group(1)
    parts = [p.strip().strip("'") for p in raw.split(",")]
    out: List[Any] = []
    for p in parts:
        if not p:
            continue
        # Try numeric coercion; fall back to string
        try:
            if "." in p:
                out.append(float(p))
            else:
                out.append(int(p))
        except ValueError:
            out.append(p)
    return out


def _extract_neq_literal(predicate: str) -> Optional[Any]:
    """
    Pull a single literal out of a `<> 'X'` or `!= 'X'` clause if present.
    Used for legacy 'PORT_IN_FLAG <> Y' style predicates that don't use NOT IN.
    """
    m = re.search(r"(?:<>|!=)\s*'?([^'\s)]+)'?", predicate)
    if not m:
        return None
    raw = m.group(1).strip()
    if not raw:
        return None
    try:
        if "." in raw:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw


def _strip_values_suffix(rest: str) -> str:
    """
    Strip a values-token suffix from the end of a column-shaped string.
    Handles the legacy forms emitted by INV_/DM_/DV_/VAL_ tokens:
        FOO_0_1               -> FOO
        FOO_01                -> FOO
        FOO_NOT_IN_0_1        -> FOO
        FOO_NOT_IN_01         -> FOO
        FOO_Y                 -> FOO        (single literal)
        FOO_Y_N               -> FOO
    Conservative: only strips when the suffix is unambiguously a values
    marker. Anything else is returned unchanged so legitimate column
    suffixes like '_KEY' or '_IND' survive.
    """
    if not rest:
        return rest

    # Pattern 1: trailing _NOT_IN_<vals> (the DV_ form)
    m = re.match(r"^(?P<col>.+?)_NOT_IN_(?P<vals>[A-Z0-9_]+)$", rest, re.I)
    if m:
        return m.group("col")

    # Pattern 2: trailing _0_1 / _1_0 / _01 / _10 (the DM_ and VAL_ forms)
    m = re.match(r"^(?P<col>.+?)_(?:0_1|1_0|01|10)$", rest, re.I)
    if m:
        return m.group("col")

    return rest


# --------------------------------------------------------------- DOMAIN_CHECK builder

def _build_domain_rule(
    token: str,
    column_raw: str,
    predicate: str,
    subkind: str,
) -> Dict[str, Any]:
    """
    Build a DOMAIN_CHECK rule dict from one of the legacy domain-family
    tokens (INV / DM / DV / DOM / VAL). The predicate text is the
    authoritative source for the allowed-values list -- the token suffix
    is only used as a column-extraction hint.
    """
    # Derive column: strip a values-marker suffix only if there is one.
    column = _strip_values_suffix(column_raw)

    # Pull values from the SQL predicate.
    values: List[Any] = _extract_in_values(predicate)
    if not values:
        # Try the `<>` / `!=` single-literal form (e.g. PORT_IN_FLAG <> 'Y')
        single = _extract_neq_literal(predicate)
        if single is not None:
            # The predicate's "<> 'Y'" semantics is "value must be 'Y' or NULL".
            # We record [Y] here; the generator's INVALID_VALUE_CHECK template
            # produces "NOT IN ('Y')" which is the same set boundary.
            values = [single]

    rule: Dict[str, Any] = {
        "rule_id": "DOMAIN_CHECK",
        "column": column,
        "error_code": token,
        "_subkind": subkind,
    }
    if values:
        rule["values"] = values
    return rule


# --------------------------------------------------------------- classifier

def _classify_token(
    token: str,
    predicate: str,
    known_columns: List[str],
) -> Optional[Dict[str, Any]]:
    """Map one token + predicate to a structured DQRule dict, or None to skip."""
    t = token.upper()

    # Reject tokens that don't look like rule codes.
    if not any(t.startswith(p) for p in RULE_PREFIXES):
        return None

    # NN_<COL>
    if t.startswith("NN_"):
        col = t[3:]
        return {
            "rule_id": "NOT_NULL",
            "column": col,
            "error_code": t,
        }

    # DUP_<COMPRESSED_COLS>
    if t.startswith("DUP_"):
        joined = t[4:]
        cols = _split_compressed_token(joined, known_columns)
        return {
            "rule_id": "DUPLICATE_CHECK",
            "columns": cols,
            "error_code": t,
        }

    # DT_<COL1>_<OP>_<COL2>
    #
    # Strategy:
    #   1. Look for the operator keyword anywhere in the middle of the
    #      token. Try each operator from longest to shortest so 'GE'
    #      can't be misread as 'G' + 'E'.
    #   2. Split the token there into col1_raw / col2_raw.
    #   3. Cross-check the predicate text -- if predicate says '<' but
    #      token says GT, prefer the predicate as ground truth.
    if t.startswith("DT_"):
        body = t[3:]                                            # everything after DT_
        rule = _classify_dt_token(body, predicate, known_columns, t)
        if rule:
            return rule
        # Malformed DT_ token -- fall through to skip
        return None

    # INVALID_<COL>
    if t.startswith("INVALID_"):
        col = t[len("INVALID_"):]
        values = _extract_in_values(predicate)
        rule: Dict[str, Any] = {
            "rule_id": "INVALID_VALUE",
            "column": col,
            "error_code": t,
        }
        if values:
            rule["values"] = values
        return rule

    # INV_<COL> -- domain-family legacy
    if t.startswith("INV_"):
        return _build_domain_rule(t, t[len("INV_"):], predicate, subkind="INV")

    # DM_<COL>(_<VALUES_TOK>)? -- domain-family legacy
    if t.startswith("DM_"):
        return _build_domain_rule(t, t[len("DM_"):], predicate, subkind="DM")

    # DV_<COL>_NOT_IN_<VALUES_TOK> -- domain-family legacy
    if t.startswith("DV_"):
        return _build_domain_rule(t, t[len("DV_"):], predicate, subkind="DV")

    # DOM_<COL> -- domain-family legacy
    if t.startswith("DOM_"):
        return _build_domain_rule(t, t[len("DOM_"):], predicate, subkind="DOM")

    # VAL_<COL>_<VALUES_TOK> -- domain-family legacy
    if t.startswith("VAL_"):
        return _build_domain_rule(t, t[len("VAL_"):], predicate, subkind="VAL")

    # RANGE_<COL>
    if t.startswith("RANGE_"):
        col = t[len("RANGE_"):]
        return {
            "rule_id": "RANGE_CHECK",
            "column": col,
            "error_code": t,
        }

    # MIN_LEN_<COL>(_N)?
    if t.startswith("MIN_LEN_"):
        rest = t[len("MIN_LEN_"):]
        col = rest.rstrip("_0123456789").rstrip("_") or rest
        return {
            "rule_id": "MIN_LENGTH",
            "column": col,
            "error_code": t,
        }

    # MAX_LEN_<COL>(_N)?
    if t.startswith("MAX_LEN_"):
        rest = t[len("MAX_LEN_"):]
        col = rest.rstrip("_0123456789").rstrip("_") or rest
        return {
            "rule_id": "MAX_LENGTH",
            "column": col,
            "error_code": t,
        }

    # LEN_<COL>(_N)?
    if t.startswith("LEN_"):
        rest = t[len("LEN_"):]
        col = rest.rstrip("_0123456789").rstrip("_") or rest
        return {
            "rule_id": "LENGTH_CHECK",
            "column": col,
            "error_code": t,
        }

    # REGEX_<COL>
    if t.startswith("REGEX_"):
        col = t[len("REGEX_"):]
        return {
            "rule_id": "REGEX_CHECK",
            "column": col,
            "error_code": t,
        }

    # FK_<COL>
    if t.startswith("FK_"):
        col = t[len("FK_"):]
        return {
            "rule_id": "REFERENTIAL_CHECK",
            "column": col,
            "error_code": t,
        }

    return None


# --------------------------------------------------------------- DT_ helpers

# Operator -> (rule_id suffix, set of predicate symbols that confirm it).
# The predicate symbols are matched as bare comparison operators in the
# SQL text. ' = ' must be matched carefully so we don't pick up '<=' or
# '>=' or '!=' by accident -- regex below handles that.
_DT_OPERATORS = (
    # Order matters: longer keywords first so 'GE' is tried before 'G'.
    ("GE", ">="),
    ("LE", "<="),
    ("NE", "<>"),
    ("EQ", "="),
    ("GT", ">"),
    ("LT", "<"),
)


def _extract_predicate_operator(predicate: str) -> Optional[str]:
    """
    Return the first comparison operator that appears between two
    column-like expressions in the predicate text. Used to cross-check
    the operator implied by the DT_<...>_<OP>_<...> token name.

    We deliberately do not require column-name matches here -- TRUNC()
    wrappers, alias differences and whitespace make that fragile. The
    important thing is the operator itself.
    """
    if not predicate:
        return None
    # Search for the longest operators first so '>=' isn't seen as '>'.
    for sym in (">=", "<=", "<>", "!=", ">", "<", "="):
        # Must be surrounded by whitespace or punctuation, not part of a
        # different operator. Use a negative-lookbehind/ahead to keep
        # '=' from grabbing '==' or '<=' etc.
        if sym == "=":
            m = re.search(r"(?<![<>=!])=(?!=)", predicate)
        else:
            m = re.search(re.escape(sym), predicate)
        if m:
            # Normalize '!=' -> '<>' for downstream comparison
            if sym == "!=":
                return "<>"
            return sym
    return None


def _operator_for_op_keyword(op_keyword: str) -> Optional[str]:
    """Map DT_ keyword (GT/LT/GE/LE/EQ/NE) to its SQL operator symbol."""
    for kw, sym in _DT_OPERATORS:
        if kw == op_keyword:
            return sym
    return None


def _op_keyword_for_operator(sym: str) -> Optional[str]:
    """Map SQL operator symbol back to DT_ keyword."""
    for kw, s in _DT_OPERATORS:
        if s == sym:
            return kw
    return None


def _classify_dt_token(
    body: str,
    predicate: str,
    known_columns: List[str],
    full_token: str,
) -> Optional[Dict[str, Any]]:
    """
    Body is everything after the leading 'DT_'. Try to split it as
        <col1_raw>_<OP>_<col2_raw>
    where OP is one of GT/LT/GE/LE/EQ/NE. Returns None if the body
    doesn't contain a recognisable operator keyword.
    """
    # Find every position where an operator keyword could sit, then
    # pick the split that yields two non-empty columns.
    candidates: List[Dict[str, Any]] = []
    for op_keyword, op_sym in _DT_OPERATORS:
        # Look for '_<OP>_' delimited operator
        target = f"_{op_keyword}_"
        idx = 0
        while True:
            pos = body.find(target, idx)
            if pos < 0:
                break
            col1_raw = body[:pos]
            col2_raw = body[pos + len(target):]
            if col1_raw and col2_raw:
                candidates.append({
                    "op_keyword": op_keyword,
                    "op_sym": op_sym,
                    "col1_raw": col1_raw,
                    "col2_raw": col2_raw,
                })
            idx = pos + 1

    if not candidates:
        return None

    # Prefer the candidate whose operator the predicate confirms.
    predicate_op = _extract_predicate_operator(predicate)

    chosen: Optional[Dict[str, Any]] = None
    if predicate_op:
        for cand in candidates:
            if cand["op_sym"] == predicate_op:
                chosen = cand
                break

    if chosen is None:
        # No predicate evidence -- take the first candidate (leftmost split).
        chosen = candidates[0]

    # If predicate disagrees with the token, prefer predicate as ground truth.
    final_op_keyword = chosen["op_keyword"]
    final_op_sym = chosen["op_sym"]
    if predicate_op and predicate_op != final_op_sym:
        derived_kw = _op_keyword_for_operator(predicate_op)
        if derived_kw:
            final_op_keyword = derived_kw
            final_op_sym = predicate_op

    col1 = _expand_compressed_or_prefix(chosen["col1_raw"], known_columns) or chosen["col1_raw"]
    col2 = _expand_compressed_or_prefix(chosen["col2_raw"], known_columns) or chosen["col2_raw"]

    return {
        "rule_id": f"DATE_{final_op_keyword}",
        "column": col1,
        "ref_column": col2,
        "operator": final_op_sym,
        "error_code": full_token,
    }


# --------------------------------------------------------------- public API

def infer_dq_rules_from_sql(
    sql: str,
    known_columns: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Reverse-engineer structured DQRule dicts from a saved DQ SQL string.

    Each rule is tagged ``_inferred: True`` so the UI can show its
    "Rules inferred from saved SQL" banner. Returns an empty list on
    bad input -- never raises.

    `known_columns` (optional) is the list of source table column names
    used to expand compressed tokens like 'SITEID_ACCOUNTNBR' back into
    ['SITE_ID', 'ACCOUNT_NBR']. Without it, falls back to a naive split.
    """
    if not sql or not isinstance(sql, str):
        return []

    cols = list(known_columns or [])
    rules: List[Dict[str, Any]] = []
    seen: set = set()

    try:
        for match in _CASE_PATTERN.finditer(sql):
            predicate = (match.group("predicate") or "").strip()
            token = (match.group("token") or "").strip()
            if not token or token in seen:
                continue
            seen.add(token)
            rule = _classify_token(token, predicate, cols)
            if rule is None:
                continue
            rule["_inferred"] = True
            rules.append(rule)
    except Exception:                                      # noqa: BLE001
        # Inference is best-effort. A regex/parse failure must NEVER block
        # a config from loading -- return whatever we've found so far.
        return rules

    return rules
