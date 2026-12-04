"""
Config scanner: keeps the Studio's field registry in sync with the
frameworks without UI code changes.

Two evidence sources:

1. Framework code (EH / Ora2S3 Python files). A light AST data-flow pass
   finds every CONFIG_JSON key the code reads: ``cfg.get("k")``,
   ``cfg["k"]``, ``require_config(x, "k", ...)``, ``(cfg.get("a") or {}).get("b")``,
   loops over lists (``for c in src.get("select_list")`` -> ``select_list[]``)
   and ``*_cfg`` parameters (``load_cfg`` -> ``load``).
2. Stored configs in the metadata table (every key path actually used).

``scan()`` diffs that evidence against the registry:
  * keys read by code but unknown to the registry  -> added ("available")
  * keys in stored configs but unknown              -> added ("orphan")
  * registry keys no longer read by the code        -> retired ("deprecated")
  * deprecated keys read by code again              -> revived ("active")
With ``studio.scanner.auto_apply`` the diff is applied immediately and
permanently (overlay file); otherwise an admin applies it from the UI.

A background thread runs the scan daily at ``studio.scanner.daily_at``; a
file lock ensures only one uvicorn worker runs it.
"""

from __future__ import annotations

import ast
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from ..config import settings
from ..utils.logger import get_logger
from . import field_registry

log = get_logger("scanner")

ROOT_NAMES = {"cfg", "config", "config_json", "cfg_json", "job_cfg_json", "conf"}
CFG_SUFFIXES = ("_cfg", "cfg", "_config", "_conf")
# names that look like *_cfg but are framework objects, not CONFIG_JSON nodes
IGNORE_NAMES = {"lock_cfg", "retry_cfg", "email_cfg", "job_cfg", "nr_cfg_obj", "args", "self"}


# ===================================================================== code scan

class _KeyVisitor(ast.NodeVisitor):
    """Collects dotted key paths read from CONFIG_JSON-like dicts."""

    def __init__(self) -> None:
        self.paths: Set[str] = set()
        self.scopes: List[Dict[str, str]] = [{}]

    # ---- scope helpers
    def _lookup(self, name: str) -> Optional[str]:
        for sc in reversed(self.scopes):
            if name in sc:
                return sc[name]
        if name in ROOT_NAMES:
            return ""
        if name in IGNORE_NAMES:
            return None
        for suf in CFG_SUFFIXES:
            if name.endswith(suf) and len(name) > len(suf):
                base = name[: -len(suf)].rstrip("_")
                if base in ("table_to_s3", "s3_to_s3"):
                    return f"{base}_config"
                # "~" marks a path known only relative to an unknown parent
                return ("~" + base) if base and not base.startswith("_") else None
        return None

    def _bind(self, name: str, path: Optional[str]) -> None:
        if path is not None:
            self.scopes[-1][name] = path

    # ---- expression -> path
    def path_of(self, node: ast.AST) -> Optional[str]:
        if isinstance(node, ast.Name):
            return self._lookup(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr in ("config_json", "cfg"):
                return ""
            return None
        if isinstance(node, ast.BoolOp):                 # (x.get("a") or {})
            for v in node.values:
                p = self.path_of(v)
                if p is not None:
                    return p
            return None
        if isinstance(node, ast.Subscript):
            base = self.path_of(node.value)
            key = _const_str(node.slice)
            if base is not None and key is not None:
                return _join(base, key)
            return None
        if isinstance(node, ast.Call):
            func = node.func
            # x.get("k", default) / x.setdefault("k", ...)
            if isinstance(func, ast.Attribute) and func.attr in ("get", "setdefault", "pop") and node.args:
                base = self.path_of(func.value)
                key = _const_str(node.args[0])
                if base is not None and key is not None:
                    return _join(base, key)
            # helper(x, "k", ...)  e.g. require_config(cfg, "mode", "config")
            fname = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if len(node.args) >= 2 and _is_getter_name(fname):
                base = self.path_of(node.args[0])
                key = _const_str(node.args[1])
                if base is not None and key is not None and _looks_like_key(key):
                    return _join(base, key)
            # str(x.get(...)), int(...), (..).strip() etc. -> unwrap
            if isinstance(func, ast.Name) and func.id in ("str", "int", "float", "bool", "list", "dict", "tuple") and node.args:
                return self.path_of(node.args[0])
            if isinstance(func, ast.Attribute) and func.attr in ("strip", "upper", "lower", "items", "values"):
                return self.path_of(func.value)
        return None

    # ---- visitors
    def visit_FunctionDef(self, node):
        self.scopes.append({})
        self.generic_visit(node)
        self.scopes.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node):
        p = self.path_of(node.value)
        for t in node.targets:
            if isinstance(t, ast.Name):
                self._bind(t.id, p)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None and isinstance(node.target, ast.Name):
            self._bind(node.target.id, self.path_of(node.value))
        self.generic_visit(node)

    def visit_For(self, node):
        p = self.path_of(node.iter)
        if p is not None and isinstance(node.target, ast.Name):
            self._bind(node.target.id, p + "[]")
            self.paths.add(p)
        self.generic_visit(node)

    def visit_comprehension(self, node):
        p = self.path_of(node.iter)
        if p is not None and isinstance(node.target, ast.Name):
            self._bind(node.target.id, p + "[]")
            self.paths.add(p)
        self.generic_visit(node)

    def visit_Call(self, node):
        p = self.path_of(node)
        if p:
            self.paths.add(p)
        self.generic_visit(node)

    def visit_Subscript(self, node):
        p = self.path_of(node)
        if p:
            self.paths.add(p)
        self.generic_visit(node)


def _const_str(node) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _is_getter_name(name: str) -> bool:
    n = (name or "").lower()
    return any(t in n for t in ("config", "cfg", "get", "req", "opt", "flag", "bool", "int", "str"))  \
        and n not in ("join", "getattr", "isinstance", "print")


def _looks_like_key(s: str) -> bool:
    if s == "DQ_SQL":
        return True
    return bool(s) and len(s) <= 64 and s.replace("_", "").isalnum() and not s.isupper()


def _join(base: str, key: str) -> str:
    if key.endswith("[]"):
        key = key[:-2]
    return f"{base}.{key}" if base else key


def extract_code_paths(source: str) -> Set[str]:
    """Key paths read by framework code.

    Absolute paths start at the CONFIG_JSON root ('load.type'); paths found
    through ``*_cfg`` variables are relative and prefixed with '~'
    ('~load.type' = some '...load.type').
    """
    tree = ast.parse(source)
    v = _KeyVisitor()
    v.visit(tree)
    out = set()
    for p in v.paths:
        p = p.replace(".~", ".").strip(".")
        if p and not p.lstrip("~").startswith("[]"):
            out.add(p)
    return out


class _FactVisitor(_KeyVisitor):
    """Besides the keys: the default the code uses when a key is left out, and the values it accepts for a key."""

    def __init__(self) -> None:
        super().__init__()
        self.defaults: Dict[str, Any] = {}
        self.choices: Dict[str, List[Any]] = {}

    def visit_Call(self, node):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == "get" and len(node.args) == 2 and isinstance(node.args[1], ast.Constant):
            p = self.path_of(node)
            if p and node.args[1].value is not None:
                self.defaults.setdefault(p, node.args[1].value)
        super().visit_Call(node)

    def visit_Compare(self, node):
        # if mode not in ("PERCENT", "COUNT"): raise ...   (the variable was read from a key a few lines above)
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.NotIn, ast.In)) and isinstance(node.comparators[0], (ast.Tuple, ast.List, ast.Set)):
            vals = [e.value for e in node.comparators[0].elts if isinstance(e, ast.Constant) and isinstance(e.value, (str, int))]
            p = self.path_of(node.left)
            truthy = {str(x).lower() for x in vals} <= {"true", "false", "y", "n", "yes", "no", "1", "0", "t", "f"}      # a yes/no test, not a list of choices
            if p and not truthy and len(vals) >= 2 and len(vals) == len(node.comparators[0].elts) and isinstance(node.ops[0], ast.NotIn):
                self.choices.setdefault(p, vals)
        self.generic_visit(node)


def extract_code_facts(source: str) -> Dict[str, Any]:
    """What the framework code itself says about its keys: {"defaults": {path: value}, "choices": {path: [accepted values]}}.
    Read from the syntax tree only; the code is never imported or run."""
    v = _FactVisitor()
    v.visit(ast.parse(source))
    clean = lambda p: p.replace(".~", ".").strip(".").lstrip("~")  # noqa: E731
    return {"defaults": {clean(p): d for p, d in sorted(v.defaults.items()) if clean(p)},
            "choices": {clean(p): c for p, c in sorted(v.choices.items()) if clean(p)}}


# ----------------------------------------------------------- framework code an admin uploaded, kept for later scans and drafts
_SECRET_LINE = re.compile(r"""(?ix)(
      \b(pass(word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key)\b\s*=\s*["'][^"'\s{}$%<>]{6,}["']     # password = "literal"
    | AKIA[0-9A-Z]{16}
    | -----BEGIN\s[A-Z\s]*PRIVATE\sKEY-----
    | \b[a-z][a-z0-9+.-]*://[^\s/:@"']+:[^\s/@"']{3,}@                                                  # scheme://user:password@host
    )""")


def code_dir() -> Path:
    d = field_registry.state_dir() / "framework_code"
    d.mkdir(parents=True, exist_ok=True)
    return d


def secret_lines(text: str) -> List[int]:
    """Line numbers that look like a credential written into the code. Only the numbers are ever reported, never the text."""
    return [i for i, line in enumerate(text.splitlines(), 1) if _SECRET_LINE.search(line)]


def store_code(framework: str, text: str, actor: str, filename: str = "") -> Dict[str, Any]:
    """Keep an uploaded framework source on this server so later scans and config drafts read it. Refused when it does not parse or when a line
    looks like a credential. The code is only ever parsed, never imported or run."""
    if framework not in ("eh", "s3"):
        raise ValueError("unknown framework")
    bad = secret_lines(text)
    if bad:
        raise ValueError("The file was not stored: line(s) " + ", ".join(map(str, bad[:10])) + " look like a credential written into the code. "
                         "Remove them and upload again.")
    facts = extract_code_facts(text)                       # SyntaxError when it is not Python
    keys = extract_code_paths(text)
    import hashlib
    meta = {"framework": framework, "file": os.path.basename(filename or "")[:120], "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "lines": text.count("\n") + 1, "keys": len(keys), "defaults": len(facts["defaults"]), "choices": len(facts["choices"]),
            "uploaded_by": actor, "uploaded_at": datetime.now().isoformat(timespec="seconds")}
    d = code_dir()
    tmp = d / f"{framework}.py.tmp"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, d / f"{framework}.py.txt")              # .txt: kept as text, so nothing can import it by accident
    (d / f"{framework}.json").write_text(json.dumps(meta), encoding="utf-8")
    _FACTS.pop(framework, None)
    return meta


def stored_code(framework: str) -> Optional[str]:
    try:
        return (code_dir() / f"{framework}.py.txt").read_text(encoding="utf-8")
    except OSError:
        return None


def code_status() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for fw in ("eh", "s3"):
        try:
            out[fw] = json.loads((code_dir() / f"{fw}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out[fw] = None
    return out


_FACTS: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def code_facts(framework: str) -> Dict[str, Any]:
    """Defaults and accepted values read from the framework code known to this server (an upload, else the configured source). Empty when none."""
    hit = _FACTS.get(framework)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    facts: Dict[str, Any] = {"defaults": {}, "choices": {}}
    try:
        code = _code_sources(framework)
        if code:
            facts = extract_code_facts(code)
    except (SyntaxError, OSError, ValueError):
        pass
    _FACTS[framework] = (time.time(), facts)
    return facts


def code_string_literals(source: str) -> Set[str]:
    """Every string constant in the code - a safety net before retiring a key."""
    out: Set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) <= 80:
            out.add(node.value)
    return out


# ===================================================================== config scan

def observed_paths(cfg: Any, prefix: str = "") -> Set[str]:
    out: Set[str] = set()
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            p = f"{prefix}.{k}" if prefix else k
            out.add(p)
            out |= observed_paths(v, p)
    elif isinstance(cfg, list):
        for el in cfg:
            if isinstance(el, dict):
                out |= observed_paths(el, prefix + "[]")
    return out


def _infer_type(values: List[Any]) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return "string"
    v = vals[0]
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, list):
        if v and isinstance(v[0], dict):
            return "object_list"
        if v and isinstance(v[0], int):
            return "int_list"
        return "string_list"
    if isinstance(v, dict):
        return "json"
    return "string"


def _value_at(cfg: Any, path: str):
    cur = cfg
    for part in path.split("."):
        if part.endswith("[]"):
            return None
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


# ===================================================================== diff

def _matches(code_path: str, reg_path: str) -> bool:
    """A code path matches a registry path (relative '~' paths on a dot boundary)."""
    rp = reg_path.replace("[]", "")
    cp = code_path.replace("[]", "")
    if cp.startswith("~"):
        cp = cp[1:]
        return rp == cp or rp.endswith("." + cp)
    return rp == cp or rp.endswith("." + cp) and "." in cp


def _classify(path: str) -> str:
    return "s3" if path.startswith(("table_to_s3_config", "s3_to_s3_config", "mode", "purge")) else "eh"


def diff(framework: str, reg_fields: List[Dict[str, Any]], code_paths: Optional[Set[str]],
         config_samples: List[Dict[str, Any]], code_literals: Optional[Set[str]] = None) -> Dict[str, Any]:
    known = {f["path"] for f in reg_fields}
    containers = {p.rsplit(".", 1)[0] for p in known if "." in p}
    item_keys = {f"{f['path']}[].{it['key']}" for f in reg_fields for it in f.get("item_fields") or []}
    added: List[Dict[str, Any]] = []
    retired: List[Dict[str, Any]] = []
    revived: List[Dict[str, Any]] = []

    # ---- stored configs
    seen: Dict[str, List[Any]] = {}
    for cfg in config_samples:
        for p in observed_paths(cfg):
            seen.setdefault(p, []).append(_value_at(cfg, p))
    total = max(1, len(config_samples))
    for p, vals in sorted(seen.items()):
        leafy = not any(isinstance(v, dict) for v in vals if v is not None)
        if not leafy or p in known or p in containers or p in item_keys:
            continue
        if "[]" in p:                        # new key inside a list item: informational
            parent = p.split("[]")[0]
            if parent in known:
                continue
        added.append({"path": p, "source": "configs", "status": "orphan",
                      "type": _infer_type(vals), "usage_pct": round(100 * len(vals) / total, 1),
                      "examples": [v for v in vals if v not in (None, "")][:3]})

    # ---- framework code
    if code_paths is not None:
        rel_known = [f["path"] for f in reg_fields]
        for cp in sorted(code_paths):
            if any(_matches(cp, rp) for rp in rel_known) or any(_matches(cp, c) for c in containers):
                continue
            if "[]" in cp:
                continue
            relative = cp.startswith("~")
            cp_clean = cp.lstrip("~")
            parent, _, leaf = cp_clean.rpartition(".")
            if relative and not parent:
                continue                      # bare relative key: no safe home
            # place relative paths under every registry container ending with their parent
            homes = [c for c in containers if parent and (c == parent or c.endswith("." + parent))]
            if not homes and not parent and not relative:
                homes = [""]
            if not homes:
                continue
            for h in homes:
                full = f"{h}.{leaf}" if h else leaf
                if full in known or any(a["path"] == full for a in added):
                    continue
                if any(k.startswith(full + ".") for k in known):
                    continue                  # a container (e.g. table_to_s3_config)
                if _classify(full) != framework and framework == "s3" and not full.startswith(("table_to_s3_config", "s3_to_s3_config", "purge", "mode")):
                    continue
                added.append({"path": full, "source": "code", "status": "available", "type": "string",
                              "code_path": cp})
        for f in reg_fields:
            in_code = any(_matches(cp, f["path"]) for cp in code_paths)
            leaf = f["path"].replace("[]", "").split(".")[-1]
            literal_present = code_literals is not None and leaf in code_literals
            if f.get("status") in ("active", "available") and not in_code and not literal_present \
                    and f.get("code_ref"):
                retired.append({"path": f["path"], "reason": "no longer read by framework code",
                                "usage_pct": f.get("usage_pct")})
            if f.get("status") == "deprecated" and in_code and f.get("deprecated_by") == "scanner":
                revived.append({"path": f["path"]})
        for a in added:
            if a["source"] == "configs" and any(_matches(cp, a["path"]) for cp in code_paths):
                a["status"] = "active"
                a["source"] = "code+configs"
    return {"added": added, "retired": retired, "revived": revived}


# ===================================================================== orchestration

def learn_maps(reg_fields: List[Dict[str, Any]], config_samples: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Learn value lookups for fields marked ``learn_from`` (e.g. recipient by keyring).

    Only a strict 1:1 relationship in the stored configs becomes a derivation;
    anything ambiguous is left for the user to fill.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for f in reg_fields:
        src = f.get("learn_from")
        if not src or f.get("status") == "deprecated" or f.get("derive_locked"):
            continue
        pairs: Dict[str, Set[str]] = {}
        for cfg in config_samples:
            k, v = _value_at(cfg, src), _value_at(cfg, f["path"])
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                pairs.setdefault(k.strip(), set()).add(v.strip())
        if not pairs or any(len(v) != 1 for v in pairs.values()):
            continue
        flat = {k: next(iter(v)) for k, v in pairs.items()}
        if any(c in x for x in list(flat) + list(flat.values()) for c in ",=|{}"):
            continue
        out[f["path"]] = {"derive": "{%s|map:%s}" % (src, ",".join(f"{k}={v}" for k, v in sorted(flat.items()))),
                          "derive_origin": "learned", "learned_pairs": len(flat)}
    return out


def _framework_of(cfg: Dict[str, Any], mapping_nm: str = "", job_nm: str = "") -> str:
    if isinstance(cfg, dict) and cfg.get("mode"):
        return "s3"
    n = f"{mapping_nm} {job_nm}".lower()
    return "s3" if "_s3" in n else "eh"


def _code_sources(framework: str, uploads: Optional[Dict[str, str]] = None) -> Optional[str]:
    if uploads and uploads.get(framework):
        return uploads[framework]
    kept = stored_code(framework)                          # the source an admin uploaded last stays in use until the next upload
    if kept:
        return kept
    srcs = (settings.app_studio().get("scanner", {}).get("framework_sources") or {}).get(framework) or []
    if isinstance(srcs, str):
        srcs = [srcs]
    texts = []
    for p in srcs:
        try:
            texts.append(Path(os.path.expanduser(p)).read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            log.warning("scanner: cannot read %s: %s", p, exc)
    return "\n\n".join(texts) if texts else None


def scan(*, uploads: Optional[Dict[str, str]] = None, apply: Optional[bool] = None,
         triggered_by: str = "manual", env: Optional[str] = None) -> Dict[str, Any]:
    """Run a full scan. Returns the report (and applies it when requested)."""
    from . import repository
    started = time.time()
    cfg_scan = settings.app_studio().get("scanner", {})
    limit = int(cfg_scan.get("sample_limit", 1000))
    samples: Dict[str, List[Dict[str, Any]]] = {"eh": [], "s3": []}
    errors: List[str] = []
    try:
        for row in repository.list_all(max_rows=limit * 2):
            cfg = row.get("config_json")
            if isinstance(cfg, dict) and cfg:
                samples[_framework_of(cfg, row.get("mapping_nm", ""), row.get("job_nm", ""))].append(cfg)
    except Exception as exc:                                       # noqa: BLE001
        errors.append(f"config read failed: {exc}")
    report: Dict[str, Any] = {"started_at": datetime.now().isoformat(timespec="seconds"),
                              "triggered_by": triggered_by, "env": env, "frameworks": {}, "errors": errors}
    reg = field_registry.load()
    for fw in ("eh", "s3"):
        code = _code_sources(fw, uploads)
        code_paths = literals = None
        if code:
            try:
                code_paths = extract_code_paths(code)
                literals = code_string_literals(code)
            except SyntaxError as exc:
                errors.append(f"{fw}: framework source does not parse: {exc}")
        d = diff(fw, reg["frameworks"][fw]["fields"], code_paths, samples[fw][:limit], literals)
        d["configs_scanned"] = len(samples[fw][:limit])
        d["learned"] = learn_maps(reg["frameworks"][fw]["fields"], samples[fw][:limit])
        d["code_scanned"] = code_paths is not None
        d["code_keys"] = len(code_paths or [])
        report["frameworks"][fw] = d
    report["duration_ms"] = int((time.time() - started) * 1000)
    report["changes"] = sum(len(d["added"]) + len(d["retired"]) + len(d["revived"])
                            for d in report["frameworks"].values())
    do_apply = cfg_scan.get("auto_apply", True) if apply is None else apply
    report["applied"] = False
    if do_apply and report["changes"]:
        field_registry.apply_scan(report, actor=triggered_by)
        report["applied"] = True
    # Learned lookups only fill blanks in new configs, so they refresh on every scan.
    field_registry.apply_learned({fw: d["learned"] for fw, d in report["frameworks"].items()})
    field_registry.record_scan(report)
    return report


def refresh_learned() -> Dict[str, List[str]]:
    """Re-learn value lookups from stored configs without running a full scan."""
    from . import repository
    limit = int(settings.app_studio().get("scanner", {}).get("sample_limit", 1000))
    samples: Dict[str, List[Dict[str, Any]]] = {"eh": [], "s3": []}
    for row in repository.list_all(max_rows=limit * 2):
        cfg = row.get("config_json")
        if isinstance(cfg, dict) and cfg:
            samples[_framework_of(cfg, row.get("mapping_nm", ""), row.get("job_nm", ""))].append(cfg)
    reg = field_registry.load()
    learned = {fw: learn_maps(reg["frameworks"][fw]["fields"], samples[fw][:limit]) for fw in samples}
    field_registry.apply_learned(learned)
    return {fw: sorted(m) for fw, m in learned.items()}


# ===================================================================== daily scheduler

_THREAD: Optional[threading.Thread] = None
_STOP = threading.Event()


def _next_run(now: datetime, hhmm: str) -> datetime:
    h, m = (int(x) for x in (hhmm or "02:30").split(":"))
    nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return nxt if nxt > now else nxt + timedelta(days=1)


def _scheduler_loop() -> None:
    try:
        refresh_learned()
    except Exception:                            # noqa: BLE001
        log.warning("could not learn field lookups at startup", exc_info=True)
    while not _STOP.is_set():
        cfg = settings.app_studio().get("scanner", {})
        nxt = _next_run(datetime.now(), str(cfg.get("daily_at", "02:30")))
        if _STOP.wait(max(5.0, (nxt - datetime.now()).total_seconds())):
            return
        if not cfg.get("enabled", True):
            continue
        with field_registry.exclusive("daily-scan", blocking=False) as got:
            if not got:
                continue                          # another worker is scanning
            last = field_registry.last_scan()
            if last and last.get("started_at", "")[:10] == datetime.now().strftime("%Y-%m-%d") \
                    and last.get("triggered_by") == "schedule":
                continue
            try:
                rep = scan(triggered_by="schedule")
                log.info("daily scan done: %s changes, applied=%s", rep["changes"], rep["applied"])
            except Exception:                    # noqa: BLE001
                log.exception("daily scan failed")


def start_scheduler() -> None:
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return
    _STOP.clear()
    _THREAD = threading.Thread(target=_scheduler_loop, name="config-scanner", daemon=True)
    _THREAD.start()


def stop_scheduler() -> None:
    _STOP.set()
