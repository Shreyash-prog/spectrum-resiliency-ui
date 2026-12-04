"""Small JSON state files that survive crashes and several workers: a read-modify-write under a file lock, written to a temp file and renamed.

  update(path, fn)   fn(dict) -> dict (mutate in place or return a new one); the result is written atomically
  read(path)         the dict, or {} when the file is missing or torn
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

try:                                                  # POSIX only; elsewhere the in-process lock still applies
    import fcntl
except ImportError:                                   # pragma: no cover
    fcntl = None                                      # type: ignore

_LOCK = threading.RLock()


def read(path: Path) -> Dict[str, Any]:
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


@contextlib.contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        fh = open(str(path) + ".lock", "a+")
        try:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_EX)
            yield
        finally:
            try:
                if fcntl:
                    fcntl.flock(fh, fcntl.LOCK_UN)
            finally:
                fh.close()


def write_atomic(path: Path, data: Dict[str, Any], indent: Optional[int] = None) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def update(path: Path, fn: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]], indent: Optional[int] = None) -> Dict[str, Any]:
    path = Path(path)
    with _locked(path):
        data = read(path)
        out = fn(data)
        data = out if isinstance(out, dict) else data
        write_atomic(path, data, indent)
        return data
