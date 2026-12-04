"""What the existing configs agree on, and a new config built from it before any model is asked.

Why:   a model shown three samples guesses the rest. The metadata table already holds the answer for most keys: nearly every config of one kind
       uses the same value (retry, chunk size, log folder pattern, file name pattern) once the table's own name is taken out of it.
How:   every stored config is flattened to key paths; the table's name inside a value becomes {TABLE} / {table}; per kind of config (framework,
       mode, incremental or history) the values are counted. A new config for table X is then assembled without a model:
         1. a key that nearly every config of that kind sets the same way  -> that value, with X put back in
         2. otherwise the value another config for the same table uses      -> recipients, error table, DQ SQL, select list
         3. otherwise the most common value, when a clear majority uses it
         4. otherwise the key is left open, for the model and the reviewer
       `score()` rebuilds every stored config this way from the OTHER configs and reports, key by key, how often the result is identical. That is
       the measured accuracy of this step; it is a number read from the data, never a claim.
Where: nothing is written. The counts live in this process for a few minutes and are read again from the metadata table (read-only). Credential
       keys are never counted.
"""
from __future__ import annotations

import copy
import json
import re
import threading
import time
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

SURE = 0.9          # a value this share of the configs of one kind agree on is taken as the convention
LIKELY = 0.6        # below SURE and above this: used when nothing better is known, and said
PRESENT = 0.5       # a key fewer configs than this carry is not added on its own
MIN_KIND = 3        # fewer configs of the exact kind than this: every load type of the framework is counted together
TTL = 600

# Never taken from the convention: they belong to one table or one run. Another config for the same table may still supply them.
_OWN = re.compile(r"(^|\.)(dq_sql|DQ_SQL|dq_rules_meta|select_list|validate_select_list|extra_where|start|end|watermark_column|partition_key)$")
_RUN = re.compile(r"(^|\.)load\.(start|end)$")
_SECRET = re.compile(r"(?i)(pass(word|wd|phrase)?|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)s?$")
_ROW = ("workflow_nm", "mapping_nm", "job_nm")
_CACHE: Dict[Tuple[str, str, str], Tuple[float, List[Dict[str, Any]]]] = {}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ one config
def block_of(cfg: Dict[str, Any]) -> str:
    """ORA2S3 keeps its keys under table_to_s3_config / s3_to_s3_config; EH keeps them at the top."""
    mode = str(cfg.get("mode") or "").strip().lower()
    return f"{mode}_config" if mode and isinstance(cfg.get(f"{mode}_config"), dict) else ""


def _get(cfg: Any, path: str) -> Any:
    for k in path.split("."):
        if not isinstance(cfg, dict) or k not in cfg:
            return None
        cfg = cfg[k]
    return cfg


def kind_of(cfg: Dict[str, Any], fw: str) -> str:
    """eh:inc, eh:hist, s3:table_to_s3:inc, s3:s3_to_s3:hist ..."""
    b = block_of(cfg)
    lt = str(_get(cfg, f"{b}.load.type" if b else "load.type") or "").strip().upper()
    run = "hist" if lt == "M" else "inc"
    return f"{fw}:{b[:-7]}:{run}" if b else f"{fw}:{run}"


def subject_of(cfg: Dict[str, Any], fw: str, row: Optional[Dict[str, Any]] = None) -> str:
    """The table a config is for, upper case: the name that is put back into every pattern."""
    b = block_of(cfg)
    name = ""
    if fw == "eh":
        name = str(_get(cfg, "target.table") or "") or re.sub(r"(?i)_(INT|STG)$", "", str(_get(cfg, "source.table") or ""))
    elif b:
        name = str(_get(cfg, f"{b}.source.table") or "")
    name = name.split(".")[-1].strip().upper()
    if not name and row:
        m = re.search(r"(?i)(?:cmd_|biday1rpt_)(.+?)_(?:s3|eh)(?:_|$)", str(row.get("mapping_nm") or row.get("job_nm") or ""))
        name = m.group(1).upper() if m else ""
    return name if re.fullmatch(r"[A-Z][A-Z0-9_$#]{2,}", name or "") else ""


def flatten(cfg: Any, prefix: str = "") -> Dict[str, Any]:
    """Leaf values by dotted path. A list is one value. Credential keys are left out."""
    out: Dict[str, Any] = {}
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            if _SECRET.search(str(k)):
                continue
            p = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict) and v:
                out.update(flatten(v, p))
            else:
                out[p] = v
    return out


def nest(flat: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for path, v in flat.items():
        cur = out
        parts = path.split(".")
        for k in parts[:-1]:
            nxt = cur.get(k)
            if not isinstance(nxt, dict):
                nxt = cur[k] = {}
            cur = nxt
        cur[parts[-1]] = v
    return out


def _pattern(value: Any, subject: str) -> str:
    """A value as text with the table's own name taken out, so 'ERR_ACCOUNT' and 'ERR_LABOR' count as one convention."""
    s = json.dumps(value, sort_keys=True, ensure_ascii=False)
    if subject:
        s = re.sub(rf"(?<![A-Za-z0-9]){re.escape(subject)}(?![A-Za-z0-9])", "{TABLE}", s)
        s = re.sub(rf"(?<![A-Za-z0-9]){re.escape(subject.lower())}(?![A-Za-z0-9])", "{table}", s)
    return s


def _fill(pattern: str, subject: str) -> Any:
    return json.loads(pattern.replace("{TABLE}", subject).replace("{table}", subject.lower()))


def _item(row: Dict[str, Any], fw: str) -> Optional[Dict[str, Any]]:
    cfg = row.get("config_json")
    if not isinstance(cfg, dict) or not cfg:
        return None
    subject = subject_of(cfg, fw, row)
    flat = {p: _pattern(v, subject) for p, v in flatten(cfg).items()}
    for c in _ROW:
        if row.get(c):
            flat["@" + c] = _pattern(str(row[c]), subject)
    return {"kind": kind_of(cfg, fw), "subject": subject, "flat": flat, "name": str(row.get("mapping_nm") or row.get("job_nm") or ""),
            "changed": str(row.get("last_upd_iso") or row.get("last_upd_dttm") or "")}


def items_of(rows: Iterable[Dict[str, Any]], fw: str) -> List[Dict[str, Any]]:
    return [it for it in (_item(r, fw) for r in rows) if it]


# ------------------------------------------------------------------ what the configs agree on
def _counts(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    paths: Dict[str, Counter] = {}
    for it in items:
        for p, v in it["flat"].items():
            paths.setdefault(p, Counter())[v] += 1
    return {"n": len(items), "paths": paths}


def _pool(items: List[Dict[str, Any]], kind: str, skip: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], bool]:
    """The configs of one kind (without `skip`). Too few of them: every load type of the same framework and mode, and that is said."""
    same = [it for it in items if it["kind"] == kind and it is not skip]
    if len(same) >= MIN_KIND:
        return _counts(same), False
    stem = kind.rsplit(":", 1)[0]
    wide = [it for it in items if it["kind"].rsplit(":", 1)[0] == stem and it is not skip]
    return _counts(wide), bool(wide) and len(wide) > len(same)


def _sibling(items: List[Dict[str, Any]], subject: str, kind: str, skip: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Another config for the same table: the same kind first, then the same framework and mode, the most recently changed first."""
    if not subject:
        return None
    stem = kind.rsplit(":", 1)[0]
    found = [it for it in items if it["subject"] == subject and it is not skip and it["kind"].rsplit(":", 1)[0] == stem]
    found.sort(key=lambda it: it["changed"], reverse=True)
    found.sort(key=lambda it: 0 if it["kind"] == kind else 1)
    return found[0] if found else None


def _departs(sib: Dict[str, Any], path: str, pool: Optional[Dict[str, Any]]) -> bool:
    """True when the other config sets `path` differently from what most configs of its own kind do."""
    c = (pool or {}).get("paths", {}).get(path)
    if not c or not pool["n"]:
        return False
    top, cnt = c.most_common(1)[0]
    return cnt / pool["n"] >= LIKELY and sib["flat"][path] != top


def _has(pool: Optional[Dict[str, Any]], path: str) -> bool:
    return bool(pool) and path in pool["paths"]


def assemble(items: List[Dict[str, Any]], kind: str, subject: str, given: Optional[Dict[str, Any]] = None,
             skip: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A config for `subject` built from the stored ones. `given` are values already known (flat path -> value); they win.
    Returns {config, identity, source{path: [how, detail]}, open[], kind, n, sibling, wide}."""
    pool, wide = _pool(items, kind, skip)
    sib = _sibling(items, subject, kind, skip)
    n = pool["n"]
    sib_pool = _counts([it for it in items if it["kind"] == sib["kind"] and it is not skip and it is not sib]) if sib and sib["kind"] != kind else None
    flat: Dict[str, Any] = {}
    source: Dict[str, List[Any]] = {}
    open_: List[str] = []
    paths = set(pool["paths"]) | set(sib["flat"] if sib else ())
    for p in sorted(paths):
        c = pool["paths"].get(p) or Counter()
        present = sum(c.values()) / n if n else 0.0
        top, cnt = (c.most_common(1)[0] if c else ("", 0))
        share = cnt / n if n else 0.0
        in_sib = bool(sib) and p in sib["flat"]
        own = bool(_OWN.search(p))
        if _RUN.search(p):
            if present >= PRESENT or in_sib:
                open_.append(p)
            continue
        if not own and not wide and share >= SURE:
            # Nearly every config of this kind agrees. The table's other config still wins where it departs from its OWN kind's habit:
            # that is a choice made for the table (its team's recipients), not for the load type.
            if in_sib and sib["flat"][p] != top and (sib["kind"] == kind or _departs(sib, p, sib_pool)):
                flat[p], source[p] = sib["flat"][p], ["same table", sib["name"]]
            else:
                flat[p], source[p] = top, ["convention", round(share, 3)]
        elif in_sib and sib["kind"] == kind:
            flat[p], source[p] = sib["flat"][p], ["same table", sib["name"]]
        elif in_sib and (own or share < SURE):
            # the other config for this table is of the other load type: a key the two kinds set differently follows the kind, the rest follows the table
            # ...and a key where the other config only follows its own kind's habit (daily for a daily load) says nothing about this kind
            follows_kind = not own and not wide and cnt and sib["flat"][p] != top and not _departs(sib, p, sib_pool) and _has(sib_pool, p)
            if not own and not wide and sib["flat"][p] != top and (share >= LIKELY or follows_kind):
                flat[p], source[p] = top, ["likely", round(share, 3)]
            else:
                flat[p], source[p] = sib["flat"][p], ["same table", sib["name"]]
        elif not own and present >= PRESENT and share >= (SURE if wide else LIKELY):
            flat[p], source[p] = top, ["likely" if share < SURE or wide else "convention", round(share, 3)]
        elif present >= PRESENT:
            open_.append(p)
    out_flat: Dict[str, Any] = {}
    identity: Dict[str, Any] = {}
    for p, pat in flat.items():
        try:
            v = _fill(pat, subject) if subject else json.loads(pat)
        except ValueError:
            continue
        if p.startswith("@"):
            identity[p[1:]] = v
        else:
            out_flat[p] = v
    for p, v in (given or {}).items():
        out_flat[p] = v
        source[p] = ["requirements", ""]
        if p in open_:
            open_.remove(p)
    return {"config": nest(out_flat), "identity": identity, "source": {p: s for p, s in source.items() if not p.startswith("@")},
            "open": [p for p in open_ if not p.startswith("@")], "kind": kind, "n": n, "sibling": sib["name"] if sib else "", "wide": wide}


# ------------------------------------------------------------------ measured accuracy
def score(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Rebuild every stored config from the others and compare key by key. Keys of one run (the load window) are given, as a person would give them."""
    by_kind: Dict[str, Dict[str, int]] = {}
    miss: Counter = Counter()
    seen: Counter = Counter()
    tot = {"keys": 0, "same": 0, "open": 0, "wrong": 0, "configs": 0, "identical": 0, "own_keys": 0, "own_same": 0}
    for it in items:
        if not it["subject"]:
            continue
        actual = {p: v for p, v in it["flat"].items() if not p.startswith("@")}
        given = {p: json.loads(v) for p, v in actual.items() if _RUN.search(p)}
        built = assemble(items, it["kind"], it["subject"], given, skip=it)
        got = {p: _pattern(v, it["subject"]) for p, v in flatten(built["config"]).items()}
        k = by_kind.setdefault(it["kind"], {"configs": 0, "keys": 0, "same": 0})
        k["configs"] += 1
        tot["configs"] += 1
        clean = True
        for p in set(actual) | set(got):
            if _RUN.search(p):
                continue
            own = bool(_OWN.search(p))
            same = p in actual and p in got and actual[p] == got[p]
            if own:
                tot["own_keys"] += 1
                tot["own_same"] += int(same)
                continue
            seen[p] += 1
            tot["keys"] += 1
            k["keys"] += 1
            if same:
                tot["same"] += 1
                k["same"] += 1
            else:
                clean = False
                miss[p] += 1
                tot["open" if p not in got else "wrong"] += 1
        tot["identical"] += int(clean)
    pct = lambda a, b: round(100.0 * a / b, 1) if b else None  # noqa: E731
    return {"configs": tot["configs"], "keys": tot["keys"], "same": tot["same"], "accuracy_pct": pct(tot["same"], tot["keys"]),
            "left_open": tot["open"], "wrong": tot["wrong"], "wrong_pct": pct(tot["wrong"], tot["keys"]),
            "configs_identical": tot["identical"], "table_keys": tot["own_keys"], "table_keys_same": tot["own_same"],
            "table_keys_pct": pct(tot["own_same"], tot["own_keys"]),
            "by_kind": {kd: {**v, "accuracy_pct": pct(v["same"], v["keys"])} for kd, v in sorted(by_kind.items())},
            "hardest": [{"path": p, "missed": c, "of": seen[p]} for p, c in miss.most_common(15)],
            "how": "Every stored config was rebuilt from the other stored configs, given only its table and load window, and compared key by key. "
                   "Table keys (DQ SQL, select list, watermark, partition key) are counted apart: they can only come from another config for the same table."}


def summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    kinds = Counter(it["kind"] for it in items)
    out = []
    for kd, n in sorted(kinds.items()):
        c = _counts([it for it in items if it["kind"] == kd])
        sure = sum(1 for p, cc in c["paths"].items() if not p.startswith("@") and not _OWN.search(p) and cc.most_common(1)[0][1] / n >= SURE)
        out.append({"kind": kd, "configs": n, "keys": sum(1 for p in c["paths"] if not p.startswith("@")), "settled_keys": sure})
    return {"configs": len(items), "tables": len({it["subject"] for it in items if it["subject"]}), "kinds": out}


# ------------------------------------------------------------------ against a draft
def fill(entry: Dict[str, Any], built: Dict[str, Any]) -> List[str]:
    """Put into the draft what the model left out and the assembled config has. Nothing the model wrote is overwritten: a requirement can be
    worded in ways no rule can read ('two million rows a chunk'), so a difference is shown to the reviewer (see `rate`), not undone."""
    cfg = entry.get("config")
    if not isinstance(cfg, dict) or not built.get("config"):
        return []
    have = flatten(cfg)
    base = flatten(built["config"])
    added = [p for p in base if p not in have and not any(h.startswith(p + ".") or p.startswith(h + ".") for h in have)]
    for p in added:                                   # set in place: every key the model wrote stays exactly as it wrote it, for the validator to judge
        cur = cfg
        parts = p.split(".")
        for k in parts[:-1]:
            if not isinstance(cur.get(k), dict):
                cur[k] = {}
            cur = cur[k]
        cur[parts[-1]] = copy.deepcopy(base[p])
    ident = entry.get("identity") if isinstance(entry.get("identity"), dict) else {}
    for k, v in (built.get("identity") or {}).items():
        ident.setdefault(k, v)
    entry["identity"] = ident
    return added


WEIGHT = {"requirements": 1.0, "convention": 1.0, "same table": 0.9, "likely": 0.7}
MODEL_WEIGHT, UNSURE_WEIGHT, DIFFERS_WEIGHT = 0.5, 0.2, 0.4


def rate(cfg: Any, built: Dict[str, Any], unsure: Optional[List[str]] = None, added: Optional[List[str]] = None) -> Dict[str, Any]:
    """How far a finished draft is backed by what is already known, as one figure and as the keys behind it.
    Each key counts by where its value comes from: the requirements or a convention nearly every config follows 1.0, another config for the same
    table 0.9, a majority value 0.7, written by the model 0.5, differs from the convention 0.4, marked unsure by the model 0.2.
    It measures backing, not truth: a key every config agrees on can still be wrong for this table."""
    if not isinstance(cfg, dict) or not cfg:
        return {}
    have = flatten(cfg)
    base = flatten(built.get("config") or {})
    src = built.get("source") or {}
    unsure_set = set(unsure or [])
    tally: Counter = Counter()
    total = 0.0
    differs: List[str] = []
    model: List[str] = []
    for p, v in have.items():
        how = (src.get(p) or [""])[0]
        if p in unsure_set or any(p.startswith(u + ".") for u in unsure_set):
            tally["unsure"] += 1
            total += UNSURE_WEIGHT
        elif p in base and base[p] == v:
            tally[how or "likely"] += 1
            total += WEIGHT.get(how, 0.7)
        elif p in base and how in ("convention", "same table"):
            tally["differs"] += 1
            total += DIFFERS_WEIGHT
            d = src[p]
            differs.append(f"{p} (" + (f"{round(d[1] * 100)}% of existing configs use {json.dumps(base[p], ensure_ascii=False)[:80]}" if how == "convention"
                                       else f"{d[1]}, for the same table, has another value") + ")")
        else:
            tally["model"] += 1
            total += MODEL_WEIGHT
            model.append(p)
    n = len(have) or 1
    pct = int(round(100.0 * total / n))
    backed = tally["requirements"] + tally["convention"] + tally["same table"] + tally["likely"]
    notes = [f"Confidence {pct}%: {backed} of {n} keys follow the {built.get('n', 0)} existing {built.get('kind', '')} configs"
             + (f" and {built['sibling']} (same table)" if built.get("sibling") else "") + f"; {tally['model']} were written by the model"
             + (f"; {tally['differs']} differ from the existing configs" if tally["differs"] else "") + (f"; {tally['unsure']} are marked unsure" if tally["unsure"] else "") + "."]
    if built.get("wide"):
        notes.append(f"Fewer than {MIN_KIND} configs of this exact kind exist, so every load type was counted together. Check the keys a history and an incremental load set differently.")
    if added:
        notes.append("Filled from existing configs because the draft left them out: " + ", ".join(added[:12]) + (f" and {len(added) - 12} more" if len(added) > 12 else "") + ".")
    if differs:
        notes.append("Differs from existing configs, check these: " + "; ".join(differs[:8]) + (f"; and {len(differs) - 8} more" if len(differs) > 8 else "") + ".")
    if model:
        notes.append("Written by the model, with no existing config to compare against: " + ", ".join(sorted(model)[:12]) + (f" and {len(model) - 12} more" if len(model) > 12 else "") + ".")
    return {"pct": pct, "level": "high" if pct >= 90 else "medium" if pct >= 75 else "low", "keys": n, "backed": backed, "by_source": dict(tally),
            "from_configs": built.get("n", 0), "kind": built.get("kind", ""), "same_table": built.get("sibling", ""),
            "check": sorted(model)[:40], "differs": differs[:40], "notes": notes}


def prompt_block(built: Dict[str, Any]) -> str:
    if not built.get("config"):
        return ""
    return ("STARTING DRAFT, assembled from the " + str(built["n"]) + " existing configs of this kind"
            + (f" and from {built['sibling']}, an existing config for the same table" if built.get("sibling") else "")
            + ". Return it complete. Keep every value as it is unless the requirements ask for something else; change only what they ask for. "
              "A dq_sql or select list taken from another config for the same table is kept, with only the load window adjusted when the requirements need it.\n"
            + json.dumps({"config": built["config"], "identity": built.get("identity") or {}}, ensure_ascii=False, separators=(",", ":"))
            + ("\nSTILL OPEN (fill these from the requirements, the columns and the samples; list in \"unsure\" what you had to guess): " + ", ".join(built["open"]) if built.get("open") else ""))


def code_block(facts: Dict[str, Any]) -> str:
    """What the framework code itself accepts and assumes, for the prompt."""
    ch, df = facts.get("choices") or {}, facts.get("defaults") or {}
    if not ch and not df:
        return ""
    lines = ["READ FROM THE FRAMEWORK CODE (it is the code that runs the config, so it outranks a sample):"]
    lines += [f"- {p} accepts only: {', '.join(map(str, v))}" for p, v in sorted(ch.items())[:60]]
    if df:
        lines.append("- defaults the code uses when a key is left out: " + "; ".join(f"{p} = {json.dumps(v)}" for p, v in sorted(df.items())[:60]))
    return "\n".join(lines)


def code_notes(cfg: Any, facts: Dict[str, Any]) -> List[str]:
    """Values in a draft that the framework code would refuse."""
    out: List[str] = []
    for p, vals in sorted((facts.get("choices") or {}).items()):
        if "[]" in p:
            continue
        v = _get(cfg, p)
        if v is not None and not isinstance(v, (dict, list)) and str(v).strip().upper() not in {str(x).upper() for x in vals}:
            out.append(f"{p} is {json.dumps(v)}, but the framework code accepts only {', '.join(map(str, vals))}. Change it before saving.")
    return out


def given_from(brief: Dict[str, Any], fw: str, kind: str) -> Dict[str, Any]:
    """The facts read from the requirements as config paths."""
    g: Dict[str, Any] = {}
    if fw == "eh" and brief.get("target"):
        g["target.schema"], g["target.table"] = brief["schema"], brief["target"]
        if brief.get("source"):
            g["source.schema"], g["source.table"] = brief["schema"], brief["source"]
        if brief.get("load_type"):
            g["load.type"] = brief["load_type"]
    return g


def kind_for(brief: Dict[str, Any], fw: str, text: str = "") -> str:
    hist = brief.get("load_type") == "M" or bool(re.search(r"(?i)\b(history|historical|back[- ]?fill)\b", text or ""))
    if fw == "eh":
        return "eh:hist" if hist else "eh:inc"
    mode = "s3_to_s3" if re.search(r"(?i)\bs3[ _-]?to[ _-]?s3\b", text or "") else "table_to_s3"
    return f"s3:{mode}:{'hist' if hist else 'inc'}"


# ------------------------------------------------------------------ reading the stored configs
def load(fw: str, connection: Optional[str], env: str, fresh: bool = False) -> List[Dict[str, Any]]:
    """The stored configs of one framework as counted items. Read-only; kept in memory for a few minutes."""
    key = (str(env or ""), str(connection or ""), fw)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and not fresh and time.time() - hit[0] < TTL:
            return hit[1]
    from . import repository
    from .config_normalize import normalize_config
    rows = repository.list_all(framework=fw, connection=connection, max_rows=2000)
    from . import config_ai
    dead = sorted(f["path"] for f in config_ai._fw_reg(fw).get("fields") or [] if f.get("status") == "deprecated")  # noqa: SLF001
    for r in rows:
        if isinstance(r.get("config_json"), dict):
            r["config_json"] = normalize_config(copy.deepcopy(r["config_json"]), fw)
            for p in dead:                            # a retired key is not learned from the configs that still carry it
                config_ai._unset(r["config_json"], p)  # noqa: SLF001
    items = items_of(rows, fw)
    with _LOCK:
        _CACHE[key] = (time.time(), items)
    return items


def forget() -> None:
    with _LOCK:
        _CACHE.clear()
