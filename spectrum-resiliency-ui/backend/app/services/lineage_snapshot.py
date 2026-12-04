"""A stored copy of the ETL repository's table-to-table lineage, so a lineage question is answered from a local file in milliseconds instead of
from the Informatica repository (often behind a database link) every time.

Where:      <data dir>/lineage_snapshots/<env>__<connection>__<repository>.sqlite  -- the app's own folder on the server. Nothing is written to Oracle.
What:       one row per link (source table, target table, folder, workflow, worklet, session, mapping, how the link was found). No credentials, no
            connection details, no data rows: it is built with the same guarded statements as live lineage (infa_lineage), credential tables stay blocked.
Refresh:    weekly by default (SO_LINEAGE_SNAPSHOT_HOURS, 168). When a snapshot is due, the next lineage question starts a rebuild in the background and
            is answered from the existing snapshot meanwhile. An administrator can rebuild at once. SO_LINEAGE_SNAPSHOT=0 turns the whole thing off.
Retention:  the current snapshot and the previous one (<name>.prev.sqlite) are kept; older ones go when a new one completes.
Safety:     a rebuild writes a new file and swaps it in only when it finished; a failed or interrupted rebuild leaves the last good snapshot in place.

  status(ctx, cfg)                    is there one, how old, how big, is one being built, what went wrong last time
  build(ctx, cfg, ...)                read the whole repository in batches and store it (all or nothing)
  ensure(ctx, cfg)                    start a background rebuild when one is due (never blocks)
  graph(ctx, cfg)                     the snapshot in memory, or None when there is none to use
  Graph.expand(names, direction, like) one hop, in the shape infa_lineage.Client.expand returns
  changes(ctx, cfg)                   links added and removed since the previous snapshot
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..utils.logger import get_logger

log = get_logger("cox_eh.lineage_snapshot")
FOLDER = "lineage_snapshots"
BATCH = 40                       # target tables per repository round trip; halved when a statement hits the row cap
BUILD_TIME_SEC = 3 * 3600
HEARTBEAT_SEC = 120
RETRY_AFTER_FAIL_SEC = 3600
_LOCK = threading.Lock()
_MEM: Dict[str, Any] = {}        # path -> (mtime, Graph)


def enabled() -> bool:
    return (os.environ.get("SO_LINEAGE_SNAPSHOT") or "1").strip().lower() not in ("0", "off", "false", "no")


def auto() -> bool:
    """Rebuild by itself when due? Yes on a live server; in DEMO mode only when SO_LINEAGE_SNAPSHOT_AUTO=1 (the demo repository is tiny and its tests count queries)."""
    v = (os.environ.get("SO_LINEAGE_SNAPSHOT_AUTO") or "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    if v in ("1", "on", "true", "yes"):
        return True
    try:
        from ..resiliency import warehouse as wh
        return not wh.is_demo()
    except Exception:                                                   # noqa: BLE001
        return False


def max_age_hours() -> float:
    try:
        return max(1.0, min(float(os.environ.get("SO_LINEAGE_SNAPSHOT_HOURS") or 168), 24.0 * 60))
    except ValueError:
        return 168.0


def _dir() -> Path:
    from ..platform import store
    d = store.data_dir() / FOLDER
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _slug(*parts: Any) -> str:
    return "__".join(re.sub(r"[^A-Za-z0-9_.-]+", "_", str(p or "default")).strip("_")[:60] or "default" for p in parts)


def path_for(ctx: Dict[str, Any], cfg: Dict[str, Any]) -> Path:
    from . import infa_lineage as il
    from . import conn_key
    return _dir() / (_slug(ctx.get("env"), conn_key.canon(ctx.get("env"), ctx.get("connection")), il.label(cfg)) + ".sqlite")


def _prev(p: Path) -> Path:
    return p.with_name(p.name.replace(".sqlite", ".prev.sqlite"))


def _progress_file(p: Path) -> Path:
    return p.with_name(p.name.replace(".sqlite", ".progress.json"))


def _progress_write(p: Path, **kw: Any) -> None:
    """The build's own account of itself, on disk: the build may run in another process than the one that shows the panel."""
    f = _progress_file(p)
    cur = _progress_read(p)
    cur.update(kw, heartbeat=time.time(), pid=os.getpid())
    tmp = f.with_name(f.name + f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(cur))
        os.replace(tmp, f)
    except OSError:
        pass


def _progress_read(p: Path) -> Dict[str, Any]:
    try:
        return json.loads(_progress_file(p).read_text())
    except (OSError, ValueError):
        return {}


def _running(pr: Dict[str, Any]) -> bool:
    """A build is running when it said so and was heard from in the last two minutes (a build that died stops being 'running' by itself)."""
    return bool(pr.get("running")) and time.time() - float(pr.get("heartbeat") or 0) < HEARTBEAT_SEC


def _meta(p: Path) -> Dict[str, Any]:
    if not p.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            return {k: json.loads(v) for k, v in con.execute("SELECT k, v FROM meta")}
        finally:
            con.close()
    except (sqlite3.Error, ValueError):
        return {}


def status(ctx: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    p = path_for(ctx, cfg)
    m = _meta(p)
    pr = _progress_read(p)
    run = _running(pr)
    age = (time.time() - float(m["built_at"])) / 3600.0 if m.get("built_at") else None
    done, total = int(pr.get("done") or 0), int(pr.get("total") or 0)
    pct = round(100.0 * done / total, 1) if run and total else (0.0 if run else None)
    eta = None
    if run and total and done and pr.get("started"):
        rate = done / max(1.0, time.time() - float(pr["started"]))
        eta = int((total - done) / rate) if rate > 0 else None
    return {"enabled": enabled(), "exists": bool(m), "built_at": m.get("built_at"), "built_by": m.get("built_by"), "age_hours": round(age, 1) if age is not None else None,
            "links": m.get("links"), "objects": m.get("objects"), "fields": m.get("fields"), "column_lineage": m.get("column_lineage"), "seconds": m.get("seconds"), "queries": m.get("queries"), "notes": m.get("notes") or [],
            "repository": m.get("repository"), "refresh_hours": max_age_hours(), "due": enabled() and (age is None or age >= max_age_hours()),
            "building": run, "phase": pr.get("phase") if run else None, "progress": pr.get("text") if run else None, "percent": pct,
            "tables_done": done if run else None, "tables_total": total if run else None, "links_so_far": pr.get("links") if run else None,
            "started_at": pr.get("started") if run else None, "started_by": pr.get("by") if run else None, "eta_seconds": eta,
            "first_build": run and not m,
            "last_error": None if run else (pr.get("error") or None), "last_error_at": pr.get("failed_at") if not run else None,
            "previous": bool(_meta(_prev(p))), "stored_in": f"{FOLDER}/{p.name}", "size_kb": round(p.stat().st_size / 1024) if p.exists() else 0}


# ------------------------------------------------------------------ building
def _all_targets(cl: Any, progress: Optional[Callable[[str], None]] = None) -> List[str]:
    """Every table some mapping loads (latest visible versions), read in pages by name so the row cap never hides one."""
    names: List[str] = []
    after = ""
    while True:
        rows = cl.q(cl.sql.target_names(after), "Lineage snapshot: the tables mappings load")
        got = [str(r["OBJECT_NAME"]).upper() for r in rows if r.get("OBJECT_NAME")]
        new = [n for n in got if n > after]
        if not new:
            break
        names += new
        after = new[-1]
        if progress:
            progress(f"{len(names)} target tables listed")
        if len(got) < 50:                                               # a short page: that was the end
            break
    from . import infa_lineage as _il
    return sorted({_il.unshortcut(n) for n in names})                  # a shortcut and its table are one object; the batch read looks for both spellings


def build(ctx: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None, run: Any = None, batch: int = BATCH, progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Read the repository and store its links. Returns status(); raises nothing a caller must handle beyond RepoError / TimeoutError from the first statement."""
    from . import infa_lineage as il
    cfg = cfg or il.settings(ctx["actor"], ctx["env"], ctx.get("connection"))
    p = path_for(ctx, cfg)
    key = str(p)
    with _LOCK:
        if _running(_progress_read(p)):
            return status(ctx, cfg)                                    # one build at a time, whichever process started it
        t0 = time.time()
        _progress_write(p, running=True, phase="listing", text="Listing the tables that mappings load", done=0, total=0, links=0, started=t0, by=ctx.get("actor"), error=None, failed_at=None)

    def say(text: str, **kw: Any) -> None:
        _progress_write(p, text=text, **kw)
        if progress:
            progress(text)
    tmp = p.with_name(p.name + f".{os.getpid()}.{int(t0)}.building")
    try:
        cl = il.Client(cfg, run or il.make_runner(ctx, cfg, timeout_sec=180), cache_scope="snapshot", deadline=t0 + BUILD_TIME_SEC)   # the build may wait longer per statement than a person does
        names = _all_targets(cl, say)
        say(f"0 of {len(names)} tables read", phase="reading", total=len(names), done=0)
        con = sqlite3.connect(tmp)
        con.executescript("CREATE TABLE edge (source TEXT NOT NULL, target TEXT NOT NULL, body TEXT NOT NULL);"
                          "CREATE TABLE field (source TEXT, source_column TEXT, target TEXT NOT NULL, target_column TEXT NOT NULL, folder TEXT, mapping TEXT, expression TEXT);"
                          "CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);")
        links, objects, notes = 0, set(), []
        fields, col_state = 0, ("on" if il.columns_on() else "switched off (SO_LINEAGE_COLUMNS=0)")

        def read_fields(grp: List[str]) -> List[Dict[str, Any]]:
            """Field-to-field links for these target tables; a batch that hits the row cap is read again in halves."""
            cut0 = len(cl.truncated)
            rows = cl.field_links(grp, "target")
            if len(cl.truncated) > cut0:
                del cl.truncated[cut0:]
                if len(grp) > 1:
                    half = len(grp) // 2
                    return read_fields(grp[:half]) + read_fields(grp[half:])
                notes.append(f"{grp[0]}: more field links than one statement may return; its column lineage may be incomplete")
            return rows
        todo: List[List[str]] = [names[i:i + batch] for i in range(0, len(names), batch)]
        done = 0
        while todo:
            grp = todo.pop(0)
            cut0 = len(cl.truncated)
            res = cl._expand(grp, "upstream", None, "")                 # noqa: SLF001 - one hop for the whole batch: who loads these tables, from what
            if len(cl.truncated) > cut0 and len(grp) > 1:               # a statement hit the row cap: the batch was too wide, read it in two halves
                del cl.truncated[cut0:]
                half = len(grp) // 2
                todo[:0] = [grp[:half], grp[half:]]
                continue
            if len(cl.truncated) > cut0:
                notes.append(f"{grp[0]}: more rows than one statement may return; its lineage may be incomplete")
            rows = []
            for e in res["edges"]:
                s, t = str(e["source"]).upper(), str(e["target"]).upper()
                objects.update((s, t))
                rows.append((s, t, json.dumps({k: e.get(k) for k in ("source", "target", "how", "instance", "origin", "repository", "folder", "mapping", "mapping_version",
                                                                      "workflow", "worklet", "session", "runs_in")}, default=str)))
            con.executemany("INSERT INTO edge VALUES (?, ?, ?)", rows)
            links += len(rows)
            if col_state == "on":
                try:
                    fr = read_fields(grp)
                    con.executemany("INSERT INTO field VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    [(f["source"], f["source_column"], f["target"], f["target_column"], f.get("folder"), f.get("mapping"), f.get("expression")) for f in fr])
                    fields += len(fr)
                except il.RepoError as exc:                             # the view is missing or not granted: table lineage goes on, column lineage is left out and says why
                    col_state = "not available: " + il.plain_error(str(exc))[:240]
                    notes.append("Column lineage was not stored: the repository's field-level view (REP_FLD_MAPPING) could not be read. " + il.plain_error(str(exc))[:200])
            done += len(grp)
            say(f"{done} of {len(names)} tables read, {links} links" + (f", {fields} column links" if fields else ""), done=done, links=links)
        say("Saving the snapshot", phase="saving", done=len(names))
        con.executescript("CREATE INDEX edge_s ON edge (source); CREATE INDEX edge_t ON edge (target);"
                          "CREATE INDEX field_t ON field (target, target_column); CREATE INDEX field_s ON field (source, source_column);")
        meta = {"built_at": time.time(), "built_by": ctx.get("actor"), "links": links, "objects": len(objects), "targets": len(names), "seconds": round(time.time() - t0, 1),
                "queries": len(cl.queries), "repository": il.label(cfg), "fields": fields, "column_lineage": col_state, "env": ctx.get("env"), "connection": ctx.get("connection"), "notes": (cl.notes + notes)[:20]}
        con.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in meta.items()])
        con.commit()
        con.close()
        os.chmod(tmp, 0o600)
        if p.exists():
            os.replace(p, _prev(p))                                     # keep exactly one earlier snapshot
        os.replace(tmp, p)
        _MEM.pop(key, None)
        _progress_write(p, running=False, phase="done", text="done", error=None, finished=time.time())
        log.info("lineage snapshot built: %s links, %s objects, %.0f s, %s queries", links, len(objects), time.time() - t0, len(cl.queries))
    except Exception as exc:                                            # noqa: BLE001 - the last good snapshot stays; the reason is kept for the panel
        msg = il.plain_error(str(exc)) if "ORA-" in str(exc) else ("The rebuild ran out of time." if isinstance(exc, TimeoutError) else str(exc)[:300])
        _progress_write(p, running=False, phase="failed", error=msg, failed_at=time.time())
        log.warning("lineage snapshot build failed: %s", msg)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return status(ctx, cfg)


def start(ctx: Dict[str, Any], cfg: Dict[str, Any], run: Any = None, detached: Optional[bool] = None) -> bool:
    """Begin a rebuild without waiting for it. On a live server it runs as a process of its own (a lineage question is asked from a short-lived tool
    process; a thread there would be cut off when the answer is done). With a `run` given, or in DEMO mode, it is a thread of this process."""
    p = path_for(ctx, cfg)
    if _running(_progress_read(p)):
        return False
    if detached is None:
        try:
            from ..resiliency import warehouse as wh
            detached = run is None and not wh.is_demo()
        except Exception:                                               # noqa: BLE001
            detached = False
    if not detached:
        threading.Thread(target=build, args=(dict(ctx), dict(cfg), run), daemon=True, name="lineage-snapshot").start()
        return True
    import subprocess
    import sys
    backend = Path(__file__).resolve().parents[2]
    arg = json.dumps({"ctx": {k: ctx.get(k) for k in ("actor", "env", "connection")}, "cfg": {k: cfg.get(k) for k in ("schema", "link", "enabled")}})
    _progress_write(p, running=True, phase="starting", text="Starting", done=0, total=0, links=0, started=time.time(), by=ctx.get("actor"), error=None, failed_at=None)
    try:
        subprocess.Popen([sys.executable, "-m", "app.services.lineage_snapshot", arg], cwd=str(backend), env={**os.environ, "PYTHONPATH": str(backend)},
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as exc:
        _progress_write(p, running=False, phase="failed", error=f"The rebuild could not be started: {exc}", failed_at=time.time())
        return False


def ensure(ctx: Dict[str, Any], cfg: Dict[str, Any], run: Any = None) -> bool:
    """Start a rebuild in the background when one is due. True when one was started. Never blocks and never raises."""
    try:
        if not enabled() or not cfg.get("enabled") or not auto():
            return False
        st = status(ctx, cfg)
        if st["building"] or not st["due"]:
            return False
        if st.get("last_error") and time.time() - float(st.get("last_error_at") or 0) < RETRY_AFTER_FAIL_SEC:
            return False                                                # it failed a moment ago: do not hammer the repository, try again later
        return start(ctx, cfg, run)
    except Exception:                                                   # noqa: BLE001
        return False


# ------------------------------------------------------------------ reading
class Graph:
    def __init__(self, p: Path) -> None:
        self.meta = _meta(p)
        self.path = p
        self.up: Dict[str, List[Dict[str, Any]]] = {}                   # target -> the links that load it
        self.down: Dict[str, List[Dict[str, Any]]] = {}                 # source -> the links that read it
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            for s, t, body in con.execute("SELECT source, target, body FROM edge"):
                e = json.loads(body)
                self.up.setdefault(t, []).append(e)
                self.down.setdefault(s, []).append(e)
        finally:
            con.close()
        self.names = sorted(set(self.up) | set(self.down))

    def closure(self, name: str, direction: str, cap: int = 20000) -> Dict[str, Any]:
        """Every object upstream (or downstream) of a table in the whole stored lineage: how many there are and how many levels deep. In memory, no statement."""
        side, far = (self.up, "source") if direction == "upstream" else (self.down, "target")
        start = str(name).upper()
        seen, frontier, levels = {start}, [start], 0
        while frontier and len(seen) <= cap:
            nxt = []
            for n in frontier:
                for e in side.get(n, []):
                    t = str(e.get(far) or "").upper()
                    if t and t not in seen:
                        seen.add(t)
                        nxt.append(t)
            if nxt:
                levels += 1
            frontier = nxt
        return {"objects": len(seen) - 1, "levels": levels, "capped": len(seen) > cap}

    def has_fields(self) -> bool:
        return bool(self.meta.get("fields"))

    def fields(self, tables: Sequence[str], side: str = "target") -> List[Dict[str, Any]]:
        """Field-to-field links of these tables, read from the file on demand (they can be many; they are not held in memory)."""
        names = sorted({str(t).upper() for t in tables if t})
        if not names or not self.has_fields():
            return []
        col = "target" if side == "target" else "source"
        keys = ("source", "source_column", "target", "target_column", "folder", "mapping", "expression")
        out: List[Dict[str, Any]] = []
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            for i in range(0, len(names), 400):
                part = names[i:i + 400]
                for r in con.execute(f"SELECT source, source_column, target, target_column, folder, mapping, expression FROM field WHERE {col} IN ({', '.join('?' * len(part))}) "
                                     "ORDER BY target, target_column, source, source_column", part):
                    out.append(dict(zip(keys, r)))
        except sqlite3.Error:
            return []
        finally:
            con.close()
        return out

    def label(self) -> str:
        at = self.meta.get("built_at")
        return "snapshot of " + (time.strftime("%d %b %Y %H:%M", time.localtime(float(at))) if at else "unknown date")

    def match(self, like: str) -> List[str]:
        """Names matching an Oracle LIKE pattern (% and _, backslash escapes), as the live statements match them."""
        rx, i = "", 0
        while i < len(like):
            c = like[i]
            if c == "\\" and i + 1 < len(like):
                rx += re.escape(like[i + 1]); i += 2; continue
            rx += ".*" if c == "%" else "." if c == "_" else re.escape(c)
            i += 1
        r = re.compile("^" + rx + "$", re.I)
        return [n for n in self.names if r.match(n)]

    def expand(self, names: Sequence[str], direction: str, like: Optional[str] = None, folder: str = "") -> Dict[str, Any]:
        from . import infa_lineage as il
        want = sorted({il.bare(n) for n in names if n} | set(self.match(like) if like else []))
        side = self.up if direction == "upstream" else self.down
        f = (folder or "").upper()
        edges = [dict(e) for n in want for e in side.get(n, []) if not f or str(e.get("folder") or "").upper() == f]
        return {"edges": edges, "mappings": [], "matched": [n for n in want if side.get(n)], "queries": [], "notes": []}


def graph(ctx: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[Graph]:
    """The stored lineage for this environment, connection and repository, or None (switched off, never built, unreadable)."""
    if not enabled():
        return None
    p = path_for(ctx, cfg)
    if not p.exists():
        return None
    try:
        mt = p.stat().st_mtime
        hit = _MEM.get(str(p))
        if hit and hit[0] == mt:
            return hit[1]
        g = Graph(p)
        _MEM[str(p)] = (mt, g)
        return g
    except (sqlite3.Error, OSError, ValueError) as exc:
        log.warning("lineage snapshot unreadable: %s", exc)
        return None


def changes(ctx: Dict[str, Any], cfg: Dict[str, Any], limit: int = 200) -> Dict[str, Any]:
    """Links in the current snapshot that the previous one did not have, and the other way round."""
    p = path_for(ctx, cfg)
    if not p.exists() or not _prev(p).exists():
        return {"ok": False, "reason": "There is no earlier snapshot to compare with yet."}

    def pairs(q: Path) -> set:
        con = sqlite3.connect(f"file:{q}?mode=ro", uri=True)
        try:
            return {(s, t, json.loads(b).get("mapping") or "") for s, t, b in con.execute("SELECT source, target, body FROM edge")}
        finally:
            con.close()
    now, was = pairs(p), pairs(_prev(p))
    fmt = lambda xs: [{"source": s, "target": t, "mapping": m} for s, t, m in sorted(xs)[:limit]]  # noqa: E731
    return {"ok": True, "current": _meta(p).get("built_at"), "previous": _meta(_prev(p)).get("built_at"), "added": fmt(now - was), "removed": fmt(was - now),
            "added_count": len(now - was), "removed_count": len(was - now)}


if __name__ == "__main__":                                              # the detached rebuild: python -m app.services.lineage_snapshot '{"ctx": {...}, "cfg": {...}}'
    import sys
    _a = json.loads(sys.argv[1])
    build(_a["ctx"], _a["cfg"])
