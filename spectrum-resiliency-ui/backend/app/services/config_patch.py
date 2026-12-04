"""Edits inside CONFIG_JSON that a key-level "set / remove key" cannot express: one entry of a list (one S3 destination, one select-list column,
one rule), and a find-and-replace that does not depend on how the text happens to be spaced.

Everything works on the parsed document, never on its text, so spaces, line breaks and key order in the stored JSON do not matter.

  targets(cfg, path)                  the values a path names; a segment may be a key, a list index, or * (every item of a list, every value of an object)
  list_remove(cfg, path, match)       drop the items of the list(s) at `path` that match -> number removed
  list_add(cfg, path, value)          append `value` to the list(s) at `path` unless an equal item is already there -> number added
  list_update(cfg, path, match, value) merge `value` into (objects) or replace (anything else) the matching items -> number changed
  loose_replace(obj, find, replace)   replace `find` inside every text value, exact first, then ignoring differences in white space -> (new, count)

A `match` is: text or a number (the item equals it, text compared without regard to case and surrounding / repeated white space; for an item that
is an object, any of its values equals it); or an object {key: value, ...} (the item is an object and every given key matches).
"""
from __future__ import annotations

import copy
import re
from typing import Any, Iterator, List, Tuple


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return re.sub(r"\s+", " ", v).strip().lower()
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    return v


def same(a: Any, b: Any) -> bool:
    """Loose equality: text without regard to case and white space, '5' equals 5, lists and objects item by item."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    na, nb = _norm(a), _norm(b)
    if na == nb and type(na) is type(nb):
        return True
    if isinstance(na, (str, float)) and isinstance(nb, (str, float)) and not isinstance(na, bool) and not isinstance(nb, bool):
        return str(na).rstrip("0").rstrip(".") == str(nb).rstrip("0").rstrip(".") if "." in str(na) + str(nb) else str(na) == str(nb)
    return False


def matches(item: Any, match: Any) -> bool:
    if isinstance(match, dict):
        return isinstance(item, dict) and bool(match) and all(k in item and same(item[k], v) for k, v in match.items())
    if isinstance(item, dict):
        return any(same(v, match) for v in item.values() if not isinstance(v, (dict, list)))
    return same(item, match)


def _parts(path: str) -> List[str]:
    return [p for p in re.split(r"[.\[\]]+", str(path or "").strip()) if p != ""]


def targets(cfg: Any, path: str) -> Iterator[Tuple[Any, Any]]:
    """(container, key) for every value `path` names, so the caller can read or replace container[key]. Nothing for a path that is not there."""
    def walk(node: Any, parts: List[str]) -> Iterator[Tuple[Any, Any]]:
        head, rest = parts[0], parts[1:]
        if head == "*":
            keys: List[Any] = list(range(len(node))) if isinstance(node, list) else list(node.keys()) if isinstance(node, dict) else []
        elif isinstance(node, list):
            keys = [int(head)] if head.lstrip("-").isdigit() and -len(node) <= int(head) < len(node) else []
        elif isinstance(node, dict):
            keys = [head] if head in node else []
        else:
            keys = []
        for k in keys:
            if not rest:
                yield node, k
            else:
                yield from walk(node[k], rest)
    parts = _parts(path)
    if parts:
        yield from walk(cfg, parts)


def list_remove(cfg: Any, path: str, match: Any) -> int:
    n = 0
    for box, key in list(targets(cfg, path)):
        cur = box[key]
        if isinstance(cur, list):
            kept = [x for x in cur if not matches(x, match)]
            n += len(cur) - len(kept)
            box[key] = kept
        elif isinstance(cur, dict) and not isinstance(match, dict):      # an object used as a list of named entries: {"ct-prod": {...}, "ct-qa": {...}}
            for k in [k for k in cur if same(k, match)]:
                del cur[k]
                n += 1
    return n


def list_add(cfg: Any, path: str, value: Any) -> int:
    parts = _parts(path)
    found = list(targets(cfg, path))
    if not found and parts and "*" not in parts and isinstance(cfg, dict):     # the list is not there yet: make it
        cur = cfg
        for p in parts[:-1]:
            if not isinstance(cur.get(p), dict):
                cur[p] = {}
            cur = cur[p]
        cur[parts[-1]] = []
        found = [(cur, parts[-1])]
    n = 0
    for box, key in found:
        cur = box[key]
        if isinstance(cur, list) and not any(same(x, value) for x in cur):
            cur.append(copy.deepcopy(value))
            n += 1
    return n


def list_update(cfg: Any, path: str, match: Any, value: Any) -> int:
    n = 0
    for box, key in list(targets(cfg, path)):
        cur = box[key]
        if not isinstance(cur, list):
            continue
        for i, item in enumerate(cur):
            if matches(item, match):
                cur[i] = {**item, **copy.deepcopy(value)} if isinstance(item, dict) and isinstance(value, dict) else copy.deepcopy(value)
                n += 1
    return n


def loose_replace(obj: Any, find: str, replace: str) -> Tuple[Any, int]:
    """Replace inside text values (and keys are left alone). Exact text first; when a value does not hold it exactly, the same words with any white
    space between them (a SQL fragment pasted with different spacing or line breaks still matches)."""
    find = str(find or "")
    if not find.strip():
        return obj, 0
    words = [re.escape(w) for w in find.split()]
    loose = re.compile(r"\s+".join(words), re.I) if len(words) > 1 else re.compile(re.escape(find.strip()), re.I)
    count = 0

    def fix(v: Any) -> Any:
        nonlocal count
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, str):
            if find in v:
                count += v.count(find)
                return v.replace(find, replace or "")
            new, k = loose.subn(lambda _m: replace or "", v)
            count += k
            return new
        return v
    return fix(obj), count
