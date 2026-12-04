"""Ranked, chunk-cited search over the documents a person attached.

  chunk_part(doc_id, part_id, title, kind, text)   -> chunks with ids like d12:p3:c7 (workbook chunks repeat the sheet name and header row)
  expand(text)                                     identifier-aware tokens: CUST_ID -> cust_id cust id, CustomerId -> customerid customer id
  DocIndex(path=None)                              SQLite FTS5 (bm25) when the build has it, else a plain-Python BM25 with the same results shape
  search_conversation(conv_id, user_id, query)     builds/refreshes the person's index from their documents and returns {chunk_id, doc, part, snippet, score}

No new dependency: sqlite3 is in the standard library. The index is a local file per person under the state directory; it is rebuilt from the documents, so it is a cache.
"""
from __future__ import annotations

import math
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

CHUNK_CHARS = 1000
OVERLAP = 0.15
ROWS_PER_CHUNK = 20
_WORD = re.compile(r"[A-Za-z0-9_]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_LOCK = threading.Lock()


def expand(text: str) -> List[str]:
    """Tokens for matching technical text: the identifier as written plus its parts, lower-cased."""
    out: List[str] = []
    for w in _WORD.findall(text or ""):
        low = w.lower()
        out.append(low)
        parts = [p for p in re.split(r"_+", _CAMEL.sub("_", w)) if p]
        if len(parts) > 1:
            out.extend(p.lower() for p in parts)
    return out


def fts5_available() -> bool:
    try:
        c = sqlite3.connect(":memory:")
        c.execute("create virtual table t using fts5(a)")
        c.close()
        return True
    except sqlite3.Error:
        return False


# ------------------------------------------------------------------ chunking
def _split_text(text: str, size: int = CHUNK_CHARS, overlap: float = OVERLAP) -> List[str]:
    text = (text or "").strip()
    if len(text) <= size:
        return [text] if text else []
    out, pos, step = [], 0, max(1, int(size * (1 - overlap)))
    while pos < len(text):
        end = min(len(text), pos + size)
        if end < len(text):                                              # break at a paragraph or line when one is near the end
            cut = max(text.rfind("\n\n", pos + step // 2, end), text.rfind("\n", pos + step // 2, end))
            if cut > pos:
                end = cut
        out.append(text[pos:end].strip())
        if end >= len(text):
            break
        pos = max(pos + 1, end - int(size * overlap))
    return [c for c in out if c]


def chunk_part(doc_id: int, part_id: str, title: str, kind: str, text: str) -> List[Dict[str, Any]]:
    """Table parts: groups of rows, each with the part title and the header row. Code parts: one chunk per statement. Text: ~1000 characters, 15% overlap."""
    chunks: List[str] = []
    if kind == "table":
        lines = [ln for ln in (text or "").split("\n") if ln.strip()]
        header, body = (lines[0], lines[1:]) if lines else ("", [])
        for i in range(0, max(1, len(body)), ROWS_PER_CHUNK):
            grp = body[i:i + ROWS_PER_CHUNK]
            if grp or not body:
                first = i + 2                                            # row 1 is the header
                chunks.append(f"[{title}] rows {first}-{first + len(grp) - 1}\n{header}\n" + "\n".join(grp))
    elif kind in ("sql", "code"):
        try:
            from daa import docmodel
            stmts = docmodel.split_statements(text or "") or [text or ""]
        except Exception:                                                # noqa: BLE001
            stmts = [text or ""]
        for s in stmts:
            for piece in _split_text(s, 1600):
                chunks.append(f"[{title}] {piece}")
    else:
        chunks = [f"[{title}] {c}" if i == 0 else c for i, c in enumerate(_split_text(text))]
    return [{"chunk_id": f"d{doc_id}:{part_id}:c{n}", "doc_id": doc_id, "part": part_id, "title": title, "text": c} for n, c in enumerate(chunks) if c.strip()]


# ------------------------------------------------------------------ the index
class DocIndex:
    def __init__(self, path: Optional[Path] = None, force_fallback: bool = False) -> None:
        self.fts = fts5_available() and not force_fallback
        self.db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._stats: Optional[Tuple[int, float, Counter]] = None
        if self.fts:
            self.db.execute("create virtual table if not exists chunks using fts5(body, title, chunk_id unindexed, doc_id unindexed, doc unindexed, part unindexed, raw unindexed)")
        else:
            self.db.execute("create table if not exists chunks(body text, title text, chunk_id text, doc_id int, doc text, part text, raw text)")
        self.db.execute("create table if not exists meta(doc_id int primary key, signature text)")

    def signature(self, doc_id: int) -> Optional[str]:
        r = self.db.execute("select signature from meta where doc_id=?", (doc_id,)).fetchone()
        return r[0] if r else None

    def replace_doc(self, doc_id: int, doc: str, chunks: List[Dict[str, Any]], signature: str = "") -> None:
        with _LOCK:
            self.db.execute("delete from chunks where doc_id=?", (doc_id,))
            self.db.executemany("insert into chunks(body,title,chunk_id,doc_id,doc,part,raw) values (?,?,?,?,?,?,?)",
                                [(" ".join(expand(c["text"])), " ".join(expand(c["title"])), c["chunk_id"], doc_id, doc, c["part"], c["text"]) for c in chunks])
            self.db.execute("insert or replace into meta(doc_id, signature) values (?,?)", (doc_id, signature))
            self.db.commit()
            self._stats = None

    def count(self) -> int:
        return self.db.execute("select count(*) from chunks").fetchone()[0]

    def search(self, query: str, k: int = 8) -> List[Dict[str, Any]]:
        toks = list(dict.fromkeys(expand(query)))
        if not toks:
            return []
        rows = self._fts(toks, k) if self.fts else self._bm25(toks, k)
        return [{"chunk_id": r[0], "doc_id": r[1], "doc": r[2], "part": r[3], "snippet": snippet(r[4], toks), "score": round(r[5], 4)} for r in rows]

    def _fts(self, toks: List[str], k: int):
        q = " OR ".join('"' + t.replace('"', "") + '"' for t in toks[:24])
        try:
            cur = self.db.execute("select chunk_id, doc_id, doc, part, raw, -bm25(chunks, 1.0, 4.0) from chunks where chunks match ? order by bm25(chunks, 1.0, 4.0) limit ?", (q, k))
            return cur.fetchall()
        except sqlite3.Error:
            return []

    def _bm25(self, toks: List[str], k: int):
        rows = self.db.execute("select chunk_id, doc_id, doc, part, raw, body, title from chunks").fetchall()
        n = len(rows)
        if not n:
            return []
        docs = [Counter((r[5] + " " + (r[6] + " ") * 3).split()) for r in rows]
        lens = [sum(d.values()) for d in docs]
        avg = sum(lens) / n or 1.0
        df = Counter(t for d in docs for t in set(d))
        scored = []
        for r, d, ln in zip(rows, docs, lens):
            s = 0.0
            for t in toks:
                f = d.get(t, 0)
                if not f:
                    continue
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * (f * 2.2) / (f + 1.2 * (0.25 + 0.75 * ln / avg))
            if s > 0:
                scored.append((r[0], r[1], r[2], r[3], r[4], s))
        scored.sort(key=lambda x: -x[5])
        return scored[:k]


def snippet(raw: str, toks: Iterable[str], width: int = 280) -> str:
    low = (raw or "").lower()
    pos = min((p for p in (low.find(t) for t in toks if len(t) > 2) if p >= 0), default=0)
    start = max(0, pos - width // 3)
    s = (raw or "")[start:start + width].replace("\n", " ")
    return ("…" if start else "") + s + ("…" if start + width < len(raw or "") else "")


# ------------------------------------------------------------------ from the person's documents
def _index_path(user_id: int) -> Path:
    from ..services.field_registry import state_dir
    d = state_dir() / "docindex"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"u{int(user_id)}.sqlite"


def search_conversation(conversation_id: int, user_id: int, query: str, k: int = 8) -> Dict[str, Any]:
    """Refresh the index for the documents of this conversation (only changed ones) and search it. Falls back to the caller's substring search on any error."""
    from daa import docmodel, documents
    q = (query or "").strip()
    if len(q) < 2:
        return {"error": "Give at least two characters to search for"}
    idx = DocIndex(_index_path(user_id))
    ids = []
    for d in documents.list_for_conversation(conversation_id, user_id):
        if d["extract_status"] != "READY":
            continue
        row = documents.get_doc(int(d["doc_id"]), user_id)
        if not row:
            continue
        ids.append(int(d["doc_id"]))
        sig = f"{row['size_bytes']}:{row.get('text_chars')}"
        if idx.signature(int(d["doc_id"])) == sig:
            continue
        path = Path(str(row["storage_path"]))
        model = docmodel.load(path) or {"parts": []}
        chunks: List[Dict[str, Any]] = []
        for p in model["parts"]:
            if p.get("kind") == "image":
                continue
            text = docmodel.part_text(path, p["id"]) or ""
            chunks += chunk_part(int(d["doc_id"]), p["id"], p.get("title") or p["id"], p.get("kind") or "text", text)
        if not chunks:                                                   # a flat document: chunk its text
            try:
                chunks = chunk_part(int(d["doc_id"]), "p0", d["file_name"], "text", Path(str(row["storage_path"]) + ".txt").read_text(encoding="utf-8"))
            except OSError:
                chunks = []
        idx.replace_doc(int(d["doc_id"]), d["file_name"], chunks, sig)
    hits = [h for h in idx.search(q, k * 3) if h["doc_id"] in ids][:k]
    return {"query": q, "hits": hits, "count": len(hits), "engine": "fts5" if idx.fts else "bm25",
            "note": "Cite the chunk_id of every statement you take from a document; read_part gives the full part."}
