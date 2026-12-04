"""Document retention: whatever document content the app holds is kept at most 48 hours, to protect people's documents and to save disk.

Policy
  SO_RETENTION_HOURS   default 48, never above 48 (a larger value is clamped)
  SO_RETENTION_TEMP_HOURS  default 6: temp, scratch and journal files (never longer than the document limit)
  SO_RETENTION_MAX_GB  optional soft cap, default off: when the document files together are larger, the oldest go first,
                       even if younger than the limit (the cap can shorten retention, it never lengthens it)

What is purged (document CONTENT only): uploaded documents and their extracted text / part files, files the agent generated
(reports, zips, updated requirement documents), generated reports, dataset parquet files and recipes, document search indexes,
S2TM drafts, per-person Claude session transcripts (they hold what the agent read), the Claude answer cache, and temp or scratch
files. Rows that describe a document (name, size, who, when) stay and are marked expired; chat text typed by people stays
under the housekeeping rules. Audit trail, query log, usage and budget records, approval metadata and the original archives
and code are never touched. Only paths inside the runtime data and state directories are considered; symlinks are never followed.

Runs every 15 minutes in a background thread (and on demand for admins). Space is given back with VACUUM, in that thread.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import stat
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

log = logging.getLogger("spectrum.retention")
MAX_HOURS = 48.0
SWEEP_EVERY_SEC = 15 * 60
_LOCK = threading.Lock()
_stop = threading.Event()
_thread: Optional[threading.Thread] = None
_vacuum_pending = threading.Event()


# ------------------------------------------------------------------ policy
def _env_float(name: str, default: Optional[float]) -> Optional[float]:
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def hours() -> float:
    h = _env_float("SO_RETENTION_HOURS", MAX_HOURS) or MAX_HOURS
    return max(0.25, min(MAX_HOURS, h))


def temp_hours() -> float:
    return max(0.1, min(hours(), _env_float("SO_RETENTION_TEMP_HOURS", 6.0) or 6.0))


def max_bytes() -> Optional[int]:
    g = _env_float("SO_RETENTION_MAX_GB", None)
    return int(g * 1024 ** 3) if g and g > 0 else None


def policy() -> Dict[str, Any]:
    return {"hours": hours(), "temp_hours": temp_hours(), "max_gb": (max_bytes() or 0) / 1024 ** 3 or None, "max_allowed_hours": MAX_HOURS}


EXPIRED_TEXT = "This file expired after 2 days and was removed."


# ------------------------------------------------------------------ directories
def _store():
    from . import store
    return store


def data_root() -> Path:
    return _store().data_dir()


def state_root() -> Optional[Path]:
    try:
        from ..services.field_registry import state_dir
        return state_dir()
    except Exception:                                                  # noqa: BLE001
        return None


def _roots() -> List[Path]:
    out = [data_root()]
    s = state_root()
    if s:
        out.append(s)
    return [Path(os.path.realpath(r)) for r in out]


def _inside(path: Path, roots: Optional[List[Path]] = None) -> bool:
    """True if the real parent directory of `path` lies inside a runtime root. The final component is never resolved (no symlink following)."""
    try:
        parent = Path(os.path.realpath(path.parent))
    except OSError:
        return False
    return any(parent == r or r in parent.parents for r in (roots or _roots()))


def _walk(root: Path) -> Iterator[Tuple[Path, os.stat_result]]:
    """Regular files under root; symlinks (files or directories) are skipped, never followed."""
    if not root.exists() or root.is_symlink():
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                yield p, st


# ------------------------------------------------------------------ locations
class Loc:
    def __init__(self, name: str, roots: Callable[[], List[Path]], *, glob: Optional[Callable[[Path], bool]] = None, temp: bool = False, document: bool = True) -> None:
        self.name, self.roots, self.glob, self.temp, self.document = name, roots, glob, temp, document


def _uploads_roots() -> List[Path]:
    d = data_root()
    out = [d / "daa" / "uploads", d / "copilot" / "uploads", d / "uploads"]
    try:
        from daa.config import get_config
        out.append(Path(get_config().uploads_dir))
    except Exception:                                                  # noqa: BLE001
        pass
    seen, res = set(), []
    for p in out:
        k = os.path.realpath(p)
        if k not in seen and _inside(Path(k) / "x"):
            seen.add(k)
            res.append(Path(k))
    return res


def _under(*parts: str, base: str = "data") -> Callable[[], List[Path]]:
    def f() -> List[Path]:
        b = data_root() if base == "data" else state_root()
        return [b.joinpath(*parts)] if b else []
    return f


def _claude_transcripts() -> List[Path]:
    d = data_root()
    out: List[Path] = []
    for base in (d / "claude_home", d / "daa" / "users", d / "copilot" / "users", d / "users"):
        if base.is_dir():
            out += [p for p in base.glob("**/projects") if p.is_dir() and not p.is_symlink()]
    return out


def _tmp_named(p: Path) -> bool:
    n = p.name.lower()
    return n.endswith((".tmp", ".part", ".partial", ".temp")) or n.startswith(("tmp", "~$", ".tmp"))


def _jsonl(p: Path) -> bool:
    return p.name.endswith(".jsonl")


def _journals() -> List[Path]:
    d = data_root() / "copilot"
    return [p for p in d.glob("**/runs") if p.is_dir() and not p.is_symlink()] if d.is_dir() else []


def _scratch_dirs() -> List[Path]:
    out: List[Path] = []
    for base in (data_root() / "copilot", data_root() / "daa", state_root()):
        if base and base.is_dir():
            for pat in ("**/scratch", "**/tmp", "**/render_tmp", "**/typst_tmp"):
                out += [p for p in base.glob(pat) if p.is_dir() and not p.is_symlink()]
    return out


def locations() -> List[Loc]:
    return [
        Loc("uploads_and_generated_files", _uploads_roots),
        Loc("generated_reports", _under("reports")),
        Loc("datasets", _under("copilot", "datasets")),
        Loc("agent_files", _under("copilot", "agent"), temp=True, document=False),
        Loc("document_search_index", _under("docindex", base="state")),
        Loc("s2tm_drafts", _under("s2tm_drafts", base="state")),
        Loc("claude_transcripts", _claude_transcripts, glob=_jsonl),
        Loc("run_journals", _journals, temp=True, document=False),
        Loc("scratch", _scratch_dirs, temp=True, document=False),
        Loc("orphan_temp_files", lambda: [r for r in (data_root(), state_root()) if r], glob=_tmp_named, temp=True, document=False),
    ]


# ------------------------------------------------------------------ file purge
_PROTECTED_DIRS = {"work", "home", "lineage_snapshots", "search_index"}          # lineage snapshots keep their own two generations (services/lineage_snapshot.py)


def _rm_empty_dirs(root: Path) -> None:
    if not root.is_dir() or root.is_symlink():
        return
    for dirpath, dirnames, _ in os.walk(root, topdown=False, followlinks=False):
        p = Path(dirpath)
        if p == root or os.path.islink(p):
            continue
        if _PROTECTED_DIRS & set(p.relative_to(root).parts):          # a per-person work / home folder is a running process's current folder even when empty
            continue
        try:
            if not any(p.iterdir()):
                p.rmdir()
        except OSError:
            pass


def _files(loc: Loc) -> List[Tuple[Path, int, float]]:
    out: Dict[str, Tuple[Path, int, float]] = {}
    roots = _roots()
    for root in loc.roots():
        for p, st in _walk(Path(root)):
            if loc.glob and not loc.glob(p):
                continue
            if not _inside(p, roots):
                continue
            out[str(p)] = (p, st.st_size, st.st_mtime)
    return list(out.values())


def _purge_file(p: Path) -> bool:
    try:
        if os.path.islink(p):
            return False
        os.unlink(p)
        return True
    except OSError:
        return False


def _sweep_files(now: float, stats: Dict[str, Dict[str, Any]]) -> None:
    h, th = hours() * 3600, temp_hours() * 3600
    for loc in locations():
        s = stats.setdefault(loc.name, _blank())
        for p, size, mtime in _files(loc):
            limit = th if loc.temp else h
            if now - mtime > limit and _purge_file(p):
                s["purged_files"] += 1
                s["freed_bytes"] += size
        for root in loc.roots():
            _rm_empty_dirs(Path(root))


def _blank() -> Dict[str, Any]:
    return {"purged_files": 0, "purged_rows": 0, "freed_bytes": 0, "held_files": 0, "held_bytes": 0}


def usage() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for loc in locations():
        s = out.setdefault(loc.name, _blank())
        for _p, size, _m in _files(loc):
            s["held_files"] += 1
            s["held_bytes"] += size
    return out


def _sweep_cap(now: float, stats: Dict[str, Dict[str, Any]]) -> int:
    cap = max_bytes()
    if not cap:
        return 0
    docs = [(loc, f) for loc in locations() if loc.document for f in _files(loc)]
    total = sum(f[1] for _l, f in docs)
    evicted = 0
    for loc, (p, size, _m) in sorted(docs, key=lambda x: x[1][2]):
        if total <= cap:
            break
        if _purge_file(p):
            total -= size
            evicted += 1
            s = stats.setdefault(loc.name, _blank())
            s["purged_files"] += 1
            s["freed_bytes"] += size
    return evicted


# ------------------------------------------------------------------ rows
def _expire_rows(now: float, stats: Dict[str, Dict[str, Any]]) -> None:
    st = _store()
    cut = now - hours() * 3600
    s = stats.setdefault("database_rows", _blank())
    # the Claude answer cache can hold text derived from documents: cache, so it is simply dropped
    try:
        s["purged_rows"] += st.exec_("DELETE FROM so_llm_cache WHERE created_at < ?", (cut,))
    except Exception:                                                  # noqa: BLE001
        pass
    # generated report rows: keep the description, mark the file expired
    try:
        for r in st.rows("SELECT report_id, path, meta FROM so_reports WHERE created_at < ?", (cut,)):
            meta = st.jload(r["meta"], {}) or {}
            if meta.get("expired") and not (r["path"] and os.path.lexists(str(r["path"]))):
                continue
            if r["path"] and os.path.lexists(str(r["path"])) and _inside(Path(str(r["path"]))) and not os.path.islink(str(r["path"])):
                try:
                    s["freed_bytes"] += os.lstat(str(r["path"])).st_size
                except OSError:
                    pass
                _purge_file(Path(str(r["path"])))
            meta["expired"] = True
            st.exec_("UPDATE so_reports SET meta = ? WHERE report_id = ?", (st.jdump(meta), r["report_id"]))
            s["purged_rows"] += 1
    except Exception:                                                  # noqa: BLE001
        pass
    # chat messages: attachment cards stay (name, size) but lose any embedded excerpt and are marked expired
    try:
        for r in st.rows("SELECT message_id, payload FROM so_messages WHERE created_at < ? AND payload LIKE '%\"attachments\"%'", (cut,)):
            pl = st.jload(r["payload"], None)
            atts = pl.get("attachments") if isinstance(pl, dict) else None
            if not atts or all(isinstance(a, dict) and a.get("expired") for a in atts):
                continue
            for a in atts:
                if isinstance(a, dict):
                    for k in ("text", "excerpt", "preview", "snippet", "content"):
                        a.pop(k, None)
                    a["expired"] = True
            st.exec_("UPDATE so_messages SET payload = ? WHERE message_id = ?", (st.jdump(pl), r["message_id"]))
            s["purged_rows"] += 1
    except Exception:                                                  # noqa: BLE001
        pass
    _expire_daa_rows(now, stats)


def _daa_path() -> Optional[Path]:
    try:
        from ..daa_bridge import store as dstore
        p = Path(dstore.db_path())
        return p if p.exists() else None
    except Exception:                                                  # noqa: BLE001
        return None


def _expire_daa_rows(now: float, stats: Dict[str, Dict[str, Any]]) -> None:
    """The Data Analysis Agent store: documents, generated files and reports older than the limit lose their file; the row stays, marked."""
    p = _daa_path()
    if not p:
        return
    s = stats.setdefault("database_rows", _blank())
    cut_local = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - hours() * 3600))
    try:
        c = sqlite3.connect(str(p), timeout=10)
    except sqlite3.Error:
        return
    try:
        for table, idcol in (("daa_documents", "doc_id"), ("daa_files", "file_id"), ("daa_reports", "report_id")):
            try:
                rows = c.execute(f"SELECT {idcol}, storage_path FROM {table} WHERE created_at < ? AND storage_path IS NOT NULL", (cut_local,)).fetchall()
            except sqlite3.Error:
                continue
            for rid, sp in rows:
                if not sp:
                    continue
                base = Path(str(sp))
                if _inside(base) and not os.path.islink(base):
                    for extra in (base, Path(str(base) + ".txt"), Path(str(base) + ".parts.json")):
                        if os.path.lexists(extra) and not os.path.islink(extra):
                            try:
                                s["freed_bytes"] += os.lstat(extra).st_size
                            except OSError:
                                pass
                            _purge_file(extra)
                    parts = Path(str(base) + ".parts")
                    if parts.is_dir() and not parts.is_symlink() and _inside(parts / "x"):
                        for q, sz in [(q, fst.st_size) for q, fst in _walk(parts)]:
                            if _purge_file(q):
                                s["freed_bytes"] += sz
                        _rm_empty_dirs(parts)
                        try:
                            parts.rmdir()
                        except OSError:
                            pass
            if table == "daa_documents":
                n = c.execute("UPDATE daa_documents SET extract_status = 'expired', text_chars = 0 WHERE created_at < ? AND extract_status != 'expired'", (cut_local,)).rowcount
                s["purged_rows"] += max(0, n)
        c.commit()
    except sqlite3.Error as exc:
        log.warning("retention: DAA store pass skipped (%s)", type(exc).__name__)
    finally:
        c.close()


# ------------------------------------------------------------------ vacuum
def _vacuum_one(path: Path, min_free_ratio: float = 0.1, min_free_bytes: int = 20 * 1024 * 1024) -> bool:
    try:
        c = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    except sqlite3.Error:
        return False
    try:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        pages = c.execute("PRAGMA page_count").fetchone()[0]
        free = c.execute("PRAGMA freelist_count").fetchone()[0]
        size = c.execute("PRAGMA page_size").fetchone()[0]
        if pages and (free / pages > min_free_ratio or free * size > min_free_bytes):
            c.execute("VACUUM")
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")      # the file only shrinks once the log is folded back in
            return True
    except sqlite3.Error:
        return False
    finally:
        c.close()
    return False


def vacuum() -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    try:
        from . import store
        out["store"] = _vacuum_one(Path(store._PATH)) if getattr(store, "_PATH", None) else False      # noqa: SLF001
    except Exception:                                                  # noqa: BLE001
        out["store"] = False
    p = _daa_path()
    if p:
        out["daa_store"] = _vacuum_one(p)
    return out


# ------------------------------------------------------------------ sweep
_last: Dict[str, Any] = {}


def _state_file() -> Path:
    return data_root() / "retention.json"


def sweep(now: Optional[float] = None, *, with_vacuum: bool = False, actor: str = "system:retention") -> Dict[str, Any]:
    """One pass. Idempotent. Counts only: no file names or content are logged."""
    global _last
    now = now or time.time()
    with _LOCK:
        t0 = time.time()
        stats: Dict[str, Dict[str, Any]] = {}
        _sweep_files(now, stats)
        try:
            _expire_rows(now, stats)
        except Exception as exc:                                       # noqa: BLE001
            log.warning("retention: row pass failed (%s)", type(exc).__name__)
        evicted = _sweep_cap(now, stats)
        held = usage()
        for name, h in held.items():
            s = stats.setdefault(name, _blank())
            s["held_files"], s["held_bytes"] = h["held_files"], h["held_bytes"]
        vac = vacuum() if with_vacuum else {}
        if not with_vacuum and any(v["purged_rows"] for v in stats.values()):
            _vacuum_pending.set()
        tot = {k: sum(v[k] for v in stats.values()) for k in ("purged_files", "purged_rows", "freed_bytes", "held_files", "held_bytes")}
        res = {"at": now, "elapsed_ms": int((time.time() - t0) * 1000), "policy": policy(), "locations": stats, "total": tot, "evicted_by_cap": evicted, "vacuumed": vac}
        _last = res
        try:
            _state_file().write_text(json.dumps(res, indent=1))
        except OSError:
            pass
        if tot["purged_files"] or tot["purged_rows"]:
            log.info("retention: purged %d files, %d rows, freed %d bytes", tot["purged_files"], tot["purged_rows"], tot["freed_bytes"])
            try:
                _store().audit("system", "RETENTION_SWEEP", actor=actor, detail={"purged_files": tot["purged_files"], "purged_rows": tot["purged_rows"], "freed_bytes": tot["freed_bytes"]})
            except Exception:                                          # noqa: BLE001
                pass
        return res


def status() -> Dict[str, Any]:
    last = _last
    if not last:
        try:
            last = json.loads(_state_file().read_text())
        except (OSError, ValueError):
            last = {}
    cur = usage()
    return {"policy": policy(), "last_sweep": last or None, "current": cur,
            "current_total_bytes": sum(v["held_bytes"] for v in cur.values()), "vacuum_pending": _vacuum_pending.is_set(),
            "kept_longer": ["audit trail", "query log", "usage and budget records", "approval metadata", "chat text typed by people (housekeeping rules)", "document names, sizes and dates"]}


# ------------------------------------------------------------------ read-time enforcement
def expired_path(path: Any, now: Optional[float] = None) -> bool:
    """True when the file exists but is older than the limit (it will be purged on the next sweep): treat it as gone."""
    try:
        st = os.lstat(str(path))
    except OSError:
        return False
    return (now or time.time()) - st.st_mtime > hours() * 3600


def available(path: Any) -> bool:
    """A file that exists and has not outlived the limit."""
    return bool(path) and os.path.lexists(str(path)) and not os.path.islink(str(path)) and not expired_path(path)


def mark_expired_attachments(messages: List[Dict[str, Any]], now: Optional[float] = None) -> List[Dict[str, Any]]:
    """For chat messages read back: attachment cards in messages older than the limit are flagged expired (no error, no link)."""
    cut = (now or time.time()) - hours() * 3600
    for m in messages:
        pl = m.get("payload")
        if isinstance(pl, dict) and isinstance(pl.get("attachments"), list) and (m.get("created_at") or 0) < cut:
            for a in pl["attachments"]:
                if isinstance(a, dict):
                    a["expired"] = True
    return messages


# ------------------------------------------------------------------ background thread
def _loop() -> None:
    _stop.wait(60)
    while not _stop.is_set():
        try:
            sweep()
            if _vacuum_pending.is_set():
                vacuum()
                _vacuum_pending.clear()
        except Exception as exc:                                       # noqa: BLE001
            log.warning("retention sweep failed (%s)", type(exc).__name__)
        _stop.wait(SWEEP_EVERY_SEC)


def start_background() -> None:
    global _thread
    if (_thread and _thread.is_alive()) or os.environ.get("SO_RETENTION", "1") == "0":
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="retention", daemon=True)
    _thread.start()


def stop_background() -> None:
    _stop.set()
