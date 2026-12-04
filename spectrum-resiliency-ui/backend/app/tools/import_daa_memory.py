"""Bring what the old Data Analysis Agent learned into Spectrum's local store.  `bin/so import-daa-memory`

The old DAA kept its learning in Oracle tables in CHARTER on the DEV EDW. Spectrum keeps the same facts on this server
(data/daa/app.db). This tool READS a fixed list of those tables and copies the shared, target-level facts across:

  DAA_KNOWLEDGE      -> daa_knowledge     joins, date axes, term -> table facts, answers, trust weights (per database target)
  DAA_DECISIONS      -> daa_decisions     only scope = 'target' rows (what was settled for a target); personal rows are not read
  DAA_SKILLS (+VERSIONS) -> daa_skills    only team / standard skills; they arrive ARCHIVED (off) for an admin to review
  DAA_EVAL_CASES     -> daa_eval_cases    regression cases; run only when an admin presses Run
  DAA_TARGETS        -> (read for the mapping only)
  DAA_MEMORY_TERMS, DAA_EVALS, DAA_LINKS -> counted, not imported: they are keyed to old users, messages and conversations,
                                            which are never read (see the report for the reason)
  DAA_USER_MEMORY    -> only with --include-user-memory AND --user-map FILE (old_user_id=email); default: skipped

It NEVER reads DAA_CONVERSATIONS, DAA_MESSAGES, DAA_QUERY_LOG, DAA_FILES, DAA_DOCUMENTS, DAA_REPORTS, DAA_USERS, DAA_SESSIONS or
DAA_FEEDBACK, and never writes to Oracle: the source must be the DEV database (asserted), every statement is a SELECT built here from
a fixed list, and the session starts with SET TRANSACTION READ ONLY. The password comes from the connection's environment variable;
it is asked for (no echo) only when that is not set, and never printed.

Default is a DRY RUN. --apply writes to the local store in one transaction after a timestamped backup of app.db;
--rollback <backup> puts the backup back. Re-running is safe: rows that are already there are left alone.
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import re
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

SOURCE_ENV = "DEV"
DEFAULT_SCHEMA = "CHARTER"
ROW_CAP = 200_000

# the ONLY tables this tool reads, with the columns it asks for
ALLOWED: Dict[str, List[str]] = {
    "DAA_TARGETS": ["env_code", "db_code", "display_name"],
    "DAA_KNOWLEDGE": ["env_code", "db_code", "kind", "k", "payload", "uses", "first_seen", "last_used"],
    "DAA_DECISIONS": ["decision_id", "scope", "env_code", "db_code", "k", "v", "source", "active", "created_at"],
    "DAA_SKILLS": ["skill_id", "env_code", "db_code", "kind", "slug", "name", "description", "scope", "version", "definition", "created_at", "updated_at"],
    "DAA_SKILL_VERSIONS": ["skill_id", "version", "definition", "change_kind", "note", "created_at"],
    "DAA_EVAL_CASES": ["env_code", "db_code", "question", "fingerprint", "expected", "origin", "status", "created_at"],
    "DAA_USER_MEMORY": ["user_id", "kind", "k", "uses", "first_seen", "last_used", "muted"],
}
# counted only (SELECT COUNT(*)); nothing else about them is read
COUNT_ONLY = ("DAA_MEMORY_TERMS", "DAA_EVALS", "DAA_LINKS")
FORBIDDEN = ("DAA_CONVERSATIONS", "DAA_MESSAGES", "DAA_QUERY_LOG", "DAA_FILES", "DAA_DOCUMENTS", "DAA_REPORTS", "DAA_USERS", "DAA_SESSIONS", "DAA_FEEDBACK")

# the old DAA's target codes -> Spectrum connections (env_code, db_code in the local store)
DEFAULT_MAP: Dict[str, List[str]] = {
    "DEV/EDW": ["DEV/CHARTER_DEDW"], "DEV/ODS": ["DEV/CHARTER_HR_DODS"],
    "UAT/EDW": ["QA/CHARTER_TEDW"], "UAT/ODS": ["QA/CHARTER_HR_TODS"],
    "PROD/EDW": ["PROD/CHARTER_PEDW", "PROD/SBEDW"], "PROD/ODS": ["PROD/CHARTER_HR_PODS"],
}

LEN = {"k_knowledge": 400, "payload": 4000, "decision_k": 200, "decision_v": 2000, "slug": 60, "name": 120, "description": 600, "note": 400,
       "question": 4000, "fingerprint": 400, "definition": 400_000, "expected": 400_000, "um_k": 200}
KNOWLEDGE_KINDS = {"term_table", "join", "date_axis", "filter", "measure", "answer", "avoid", "trust"}
DECISION_SOURCES = {"answer", "user_said", "remember", "assumption", "correction"}
CHANGE_KINDS = {"created", "edited", "patched", "restored", "forked"}
IMPORT_EMAIL = "daa-import@spectrum.local"

_SECRET = [
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|authorization|client_secret)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;)&\"']+)"), r"\1\2[redacted]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}"), "Bearer [redacted]"),
    (re.compile(r"\b[\w.$#]{1,40}/[^\s/@\"']{1,60}@[\w.\-]+(?::\d+)?(?:/[\w.\-]+)?"), "[redacted-connect-string]"),
    (re.compile(r"\b(?:sk-ant-[A-Za-z0-9_\-]{10,}|sk-[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9\-]{10,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"), "[redacted-key]"),
]


def redact(text: Any) -> Tuple[Any, int]:
    """Remove secrets from free text. Returns (clean text, number of replacements). Non-strings pass through."""
    if not isinstance(text, str) or not text:
        return text, 0
    n = 0
    for rx, rep in _SECRET:
        text, c = rx.subn(rep, text)
        n += c
    return text, n


def short(text: Any, n: int = 60) -> str:
    s = redact("" if text is None else str(text))[0]
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _ts(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%Y-%m-%d %H:%M:%S.%f")[:23] if isinstance(v, dt.datetime) else v.strftime("%Y-%m-%d 00:00:00.000")
    return str(v)


def _clip(v: Any, n: int) -> Any:
    return v if not isinstance(v, str) or len(v) <= n else v[:n]


# ------------------------------------------------------------------ the source (Oracle, read only)

class SourceRefused(RuntimeError):
    pass


def assert_dev_source(env: str, host: str = "", other_hosts: Iterable[str] = ()) -> None:
    if (env or "").strip().upper() != SOURCE_ENV:
        raise SourceRefused(f"Refused: the source must be the DEV database (got {env or 'none'}). The old DAA's memory lives in DEV only.")
    if host and host.lower() in {h.lower() for h in other_hosts}:
        raise SourceRefused("Refused: that host belongs to a QA or PROD connection, not DEV.")


class ReadOnlySource:
    """Wraps a DB-API connection. Builds every statement itself from ALLOWED / COUNT_ONLY, so no other table can be asked for."""

    def __init__(self, conn: Any, schema: str = DEFAULT_SCHEMA):
        self.conn, self.schema = conn, schema.upper()
        self._cur = conn.cursor()
        self._exec("SET TRANSACTION READ ONLY")

    def _exec(self, sql: str, binds: Optional[Dict[str, Any]] = None) -> None:
        head = sql.lstrip().upper()
        if not (head.startswith("SELECT ") or head == "SET TRANSACTION READ ONLY"):
            raise SourceRefused("Only SELECT is allowed against the source.")
        for t in FORBIDDEN:
            if re.search(rf"\b{t}\b", head):
                raise SourceRefused(f"{t} is never read.")
        self._cur.execute(sql, binds or {}) if binds else self._cur.execute(sql)

    def _fetch(self) -> List[Dict[str, Any]]:
        cols = [d[0].lower() for d in self._cur.description]
        out = []
        for r in self._cur.fetchall():
            out.append({c: (v.read() if hasattr(v, "read") else v) for c, v in zip(cols, r)})
        return out

    def rows(self, table: str, where: str = "") -> List[Dict[str, Any]]:
        if table not in ALLOWED:
            raise SourceRefused(f"{table} is not on the list of tables this tool may read.")
        self._exec(f"SELECT {', '.join(ALLOWED[table])} FROM {self.schema}.{table}" + (f" WHERE {where}" if where else "") + f" FETCH FIRST {ROW_CAP} ROWS ONLY")
        return self._fetch()

    def count(self, table: str, where: str = "") -> int:
        if table not in ALLOWED and table not in COUNT_ONLY:
            raise SourceRefused(f"{table} is not on the list of tables this tool may read.")
        self._exec(f"SELECT COUNT(*) AS n FROM {self.schema}.{table}" + (f" WHERE {where}" if where else ""))
        return int(self._fetch()[0]["n"])

    def close(self) -> None:
        try:
            self.conn.rollback()
        finally:
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass


def connect_source(connection: str = "", schema: str = DEFAULT_SCHEMA, ask: Callable[[str], str] = getpass.getpass) -> ReadOnlySource:
    """Open the DEV is_metadata connection from config/databases.yaml. The password is never printed."""
    import oracledb
    from .. import database
    from ..config import settings
    conns = database._connections_of(SOURCE_ENV)
    name = connection or next((n for n, c in conns.items() if isinstance(c, dict) and c.get("is_metadata")), "")
    cfg = conns.get(name)
    if not cfg:
        raise SourceRefused(f"No DEV connection '{name}' in config/databases.yaml.")
    other = [str(c.get("host") or "") for e, b in (settings.databases or {}).items() if str(e).upper() != SOURCE_ENV
             for c in ((b or {}).get("connections") or {}).values() if isinstance(c, dict)]
    assert_dev_source(SOURCE_ENV, str(cfg.get("host") or ""), other)
    pw = os.environ.get(cfg.get("password_env") or "", "")
    if not pw:
        pw = ask(f"Password for {cfg.get('user')} on the DEV database ({cfg.get('password_env') or 'no variable set'} is empty; not shown): ")
    database._ensure_thick(cfg)
    dsn = cfg["dsn"] if cfg.get("dsn") else oracledb.makedsn(cfg["host"], int(cfg.get("port", 1521)), service_name=cfg.get("service_name"))
    return ReadOnlySource(oracledb.connect(user=cfg["user"], password=pw, dsn=dsn), schema)


# ------------------------------------------------------------------ the plan

class TableReport:
    def __init__(self, name: str, note: str = ""):
        self.name, self.note = name, note
        self.read = 0
        self.insert: List[Tuple[str, tuple]] = []      # (local sql, params)
        self.would = 0
        self.dup = 0
        self.skipped: Dict[str, int] = {}
        self.samples: List[str] = []
        self.redacted = 0

    def skip(self, why: str, n: int = 1) -> None:
        self.skipped[why] = self.skipped.get(why, 0) + n

    def sample(self, s: str) -> None:
        if len(self.samples) < 10:
            self.samples.append(short(s))


def parse_map(pairs: Iterable[str]) -> Dict[str, List[str]]:
    m = {k: list(v) for k, v in DEFAULT_MAP.items()}
    for p in pairs or []:
        if "=" not in p:
            raise ValueError(f"--map expects OLD=NEW (for example DEV/EDW=DEV/CHARTER_DEDW), got '{p}'")
        old, new = p.split("=", 1)
        m[old.strip().upper()] = [x.strip().upper() for x in re.split(r"[+,]", new) if x.strip()]
    for old, news in m.items():
        for x in [old, *news]:
            if not re.fullmatch(r"[A-Z0-9_]+/[A-Z0-9_]+", x):
                raise ValueError(f"'{x}' is not ENV/NAME")
    return m


def parse_user_map(path: str) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            a, b = ln.split("=", 1)
            if a.strip().isdigit() and "@" in b:
                out[int(a)] = b.strip().lower()
    return out


class Local:
    """What the local store already holds (read only). A missing app.db reads as empty."""

    def __init__(self, path: Path):
        self.path, self.conn = path, None
        if path.exists():
            self.conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            self.conn.row_factory = sqlite3.Row

    def has(self, sql: str, p: tuple = ()) -> bool:
        if not self.conn:
            return False
        try:
            return self.conn.execute(sql, p).fetchone() is not None
        except sqlite3.OperationalError:
            return False

    def close(self) -> None:
        if self.conn:
            self.conn.close()


def build_plan(src: ReadOnlySource, local: Local, mapping: Dict[str, List[str]], config_conns: Optional[set], include_user_memory: bool = False,
               user_map: Optional[Dict[int, str]] = None) -> Tuple[List[TableReport], Dict[str, Any]]:
    """Read the source, decide row by row what would be inserted. Writes nothing."""
    reports: List[TableReport] = []
    info: Dict[str, Any] = {"mapping": [], "unmapped": [], "not_in_config": []}

    # --- targets (mapping only)
    rt = TableReport("DAA_TARGETS", "read for the mapping only")
    old_codes = set()
    for r in src.rows("DAA_TARGETS"):
        rt.read += 1
        key = f"{r['env_code']}/{r['db_code']}".upper()
        old_codes.add(key)
        rt.sample(key + " " + str(r.get("display_name") or ""))
    rt.note = "read for the mapping only; nothing imported"
    reports.append(rt)

    def targets_of(env: Any, db: Any) -> Tuple[List[Tuple[str, str]], str]:
        old = f"{str(env or '').upper()}/{str(db or '').upper()}"
        news = mapping.get(old)
        if not news:
            return [], f"no mapping for {old}"
        ok = []
        for n in news:
            if config_conns is not None and n not in config_conns:
                continue
            e, d = n.split("/", 1)
            ok.append((e, d))
        if not ok:
            return [], f"{' + '.join(news)} is not in config/databases.yaml"
        return ok, ""

    for old in sorted(old_codes | set(mapping)):
        news = mapping.get(old)
        row = {"old": old, "new": news or [], "in_old_db": old in old_codes}
        if not news:
            info["unmapped"].append(old)
        else:
            for n in news:
                if config_conns is not None and n not in config_conns:
                    info["not_in_config"].append(n)
        info["mapping"].append(row)

    # --- knowledge
    rk = TableReport("DAA_KNOWLEDGE", "shared per database target")
    seen = set()
    for r in src.rows("DAA_KNOWLEDGE"):
        rk.read += 1
        tg, why = targets_of(r["env_code"], r["db_code"])
        kind = str(r["kind"] or "").lower()
        if why:
            rk.skip(why); continue
        if kind not in KNOWLEDGE_KINDS:
            rk.skip(f"kind '{kind}' not known here"); continue
        k, n1 = redact(_clip(r["k"], LEN["k_knowledge"])); payload, n2 = redact(_clip(r["payload"], LEN["payload"]))
        rk.redacted += n1 + n2
        if not k or not payload:
            rk.skip("empty key or payload"); continue
        for env, db in tg:
            if (env, db, kind, k) in seen:
                rk.dup += 1; continue
            seen.add((env, db, kind, k))
            if local.has("SELECT 1 FROM daa_knowledge WHERE env_code=? AND db_code=? AND kind=? AND k=?", (env, db, kind, k)):
                rk.dup += 1; continue
            rk.would += 1
            rk.sample(f"{env}/{db} {kind} {k}")
            rk.insert.append(("INSERT OR IGNORE INTO daa_knowledge (env_code, db_code, kind, k, payload, uses, first_seen, last_used, last_query_id) VALUES (?,?,?,?,?,?,?,?,NULL)",
                              (env, db, kind, k, payload, max(int(r["uses"] or 1), 1), _ts(r["first_seen"]) or _ts(dt.datetime.now()), _ts(r["last_used"]) or _ts(dt.datetime.now()))))
    reports.append(rk)

    # --- decisions (target scope only: the SQL asks for nothing else)
    rd = TableReport("DAA_DECISIONS", "only scope 'target' is read; conversation and personal decisions are not")
    rd.skip("personal or conversation-scoped (not read)", max(src.count("DAA_DECISIONS") - src.count("DAA_DECISIONS", "scope = 'target'"), 0))
    seen = set()
    for r in src.rows("DAA_DECISIONS", "scope = 'target'"):
        rd.read += 1
        tg, why = targets_of(r["env_code"], r["db_code"])
        if why:
            rd.skip(why); continue
        src_kind = str(r["source"] or "").lower()
        if src_kind not in DECISION_SOURCES:
            rd.skip(f"source '{src_kind}' not known here"); continue
        k, n1 = redact(_clip(r["k"], LEN["decision_k"])); v, n2 = redact(_clip(r["v"], LEN["decision_v"]))
        rd.redacted += n1 + n2
        if not k or not v:
            rd.skip("empty key or value"); continue
        for env, db in tg:
            if (env, db, k, v) in seen or local.has("SELECT 1 FROM daa_decisions WHERE scope='target' AND env_code=? AND db_code=? AND k=? AND v=?", (env, db, k, v)):
                rd.dup += 1; continue
            seen.add((env, db, k, v))
            rd.would += 1
            rd.sample(f"{env}/{db} {k} = {v}")
            rd.insert.append(("INSERT INTO daa_decisions (scope, user_id, conversation_id, env_code, db_code, k, v, source, message_id, active, created_at) "
                              "VALUES ('target', {import_user}, NULL, ?, ?, ?, ?, ?, NULL, ?, ?)",
                              (env, db, k, v, src_kind, "Y" if str(r["active"] or "Y").upper() == "Y" else "N", _ts(r["created_at"]) or _ts(dt.datetime.now()))))
    reports.append(rd)

    # --- skills: team / standard only, arrive archived (off)
    rs = TableReport("DAA_SKILLS", "team and standard skills only; they arrive archived (off) until an admin restores them")
    rs.skip("private (personal; not read)", max(src.count("DAA_SKILLS") - src.count("DAA_SKILLS", "scope IN ('team', 'standard')"), 0))
    rv = TableReport("DAA_SKILL_VERSIONS", "versions of the skills above")
    skills = src.rows("DAA_SKILLS", "scope IN ('team', 'standard')")
    versions: Dict[int, List[Dict[str, Any]]] = {}
    want = {int(s["skill_id"]) for s in skills}
    for v in src.rows("DAA_SKILL_VERSIONS"):
        rv.read += 1
        if int(v["skill_id"]) in want:
            versions.setdefault(int(v["skill_id"]), []).append(v)
        else:
            rv.skip("belongs to a private skill (not imported)")
    seen = set()
    for s in skills:
        rs.read += 1
        tg, why = targets_of(s["env_code"], s["db_code"])
        if why:
            rs.skip(why)
            rv.skip("its skill was skipped", len(versions.get(int(s["skill_id"]), []))); continue
        slug = _clip(re.sub(r"[^a-z0-9_\-]+", "-", str(s["slug"] or "").lower()).strip("-"), LEN["slug"])
        definition, n1 = redact(s["definition"]); name, n2 = redact(_clip(s["name"], LEN["name"])); desc, n3 = redact(_clip(s["description"], LEN["description"]))
        rs.redacted += n1 + n2 + n3
        if not slug or not definition or not name:
            rs.skip("empty slug, name or definition")
            rv.skip("its skill was skipped", len(versions.get(int(s["skill_id"]), []))); continue
        if len(definition) > LEN["definition"]:
            rs.skip("definition too large"); rv.skip("its skill was skipped", len(versions.get(int(s["skill_id"]), []))); continue
        kind = "stack" if str(s["kind"] or "").lower() == "stack" else "skill"
        for env, db in tg:
            if (env, db, slug) in seen or local.has("SELECT 1 FROM daa_skills s JOIN daa_users u ON u.user_id = s.owner_user_id WHERE u.email=? AND s.env_code=? AND s.db_code=? AND s.slug=?", (IMPORT_EMAIL, env, db, slug)):
                rs.dup += 1; rv.dup += len(versions.get(int(s["skill_id"]), [])); continue
            seen.add((env, db, slug))
            rs.would += 1
            rs.sample(f"{env}/{db} {slug}")
            vs = []
            for v in sorted(versions.get(int(s["skill_id"]), []), key=lambda x: int(x["version"])):
                vdef, n4 = redact(v["definition"]); note, n5 = redact(_clip(v["note"], LEN["note"]))
                rv.redacted += n4 + n5
                ck = str(v["change_kind"] or "created").lower()
                vs.append((int(v["version"]), vdef, ck if ck in CHANGE_KINDS else "edited", note, _ts(v["created_at"])))
                rv.would += 1
                rv.sample(f"{env}/{db} {slug} v{int(v['version'])}")
            rs.insert.append(("SKILL", (env, db, kind, slug, name, desc, "team" if str(s["scope"]).lower() == "team" else "standard", max(int(s["version"] or 1), 1),
                                        definition, _ts(s["created_at"]) or _ts(dt.datetime.now()), vs)))
    reports += [rs, rv]

    # --- eval cases
    rc = TableReport("DAA_EVAL_CASES", "regression cases; run only when an admin presses Run")
    seen = set()
    for r in src.rows("DAA_EVAL_CASES"):
        rc.read += 1
        tg, why = targets_of(r["env_code"], r["db_code"])
        if why:
            rc.skip(why); continue
        q, n1 = redact(_clip(r["question"], LEN["question"])); fp, n2 = redact(_clip(r["fingerprint"], LEN["fingerprint"])); ex, n3 = redact(r["expected"])
        rc.redacted += n1 + n2 + n3
        if not q or not fp or not ex:
            rc.skip("empty question, fingerprint or expected"); continue
        for env, db in tg:
            if (env, db, fp) in seen or local.has("SELECT 1 FROM daa_eval_cases WHERE env_code=? AND db_code=? AND fingerprint=?", (env, db, fp)):
                rc.dup += 1; continue
            seen.add((env, db, fp))
            rc.would += 1
            rc.sample(f"{env}/{db} {q}")
            rc.insert.append(("INSERT OR IGNORE INTO daa_eval_cases (env_code, db_code, user_id, question, fingerprint, source_message_id, expected, origin, status, created_at) "
                              "VALUES (?,?,{import_user},?,?,0,?,?,?,?)",
                              (env, db, q, fp, ex, "promoted" if str(r["origin"]).lower() == "promoted" else "auto", "retired" if str(r["status"]).lower() == "retired" else "active",
                               _ts(r["created_at"]) or _ts(dt.datetime.now()))))
    reports.append(rc)

    # --- counted only
    for t, why in (("DAA_MEMORY_TERMS", "keyed to people and old conversations; the conversations are never read, so these cannot be mapped"),
                   ("DAA_EVALS", "one row per old answer (keyed to old messages and users, which are never read); the cases above carry the reusable part"),
                   ("DAA_LINKS", "edges between old message, query and decision ids; those tables are not imported, so the ids lead nowhere")):
        r = TableReport(t, "counted only")
        r.read = src.count(t)
        r.skip(why, r.read)
        reports.append(r)

    # --- user memory (off by default)
    ru = TableReport("DAA_USER_MEMORY", "personal; skipped unless --include-user-memory and --user-map")
    if not include_user_memory:
        ru.skip("skipped (personal): add --include-user-memory --user-map FILE to bring it across")
    else:
        um = user_map or {}
        for r in src.rows("DAA_USER_MEMORY"):
            ru.read += 1
            email = um.get(int(r["user_id"]))
            if not email:
                ru.skip("old user has no entry in --user-map"); continue
            k, n1 = redact(_clip(r["k"], LEN["um_k"])); ru.redacted += n1
            kind = _clip(str(r["kind"] or ""), 20)
            if local.has("SELECT 1 FROM daa_user_memory m JOIN daa_users u ON u.user_id = m.user_id WHERE u.email=? AND m.kind=? AND m.k=?", (email, kind, k)):
                ru.dup += 1; continue
            ru.would += 1
            ru.sample(f"{email.split('@')[0]} {kind} {k}")
            ru.insert.append(("USER_MEMORY", (email, kind, k, max(int(r["uses"] or 1), 1), _ts(r["first_seen"]), _ts(r["last_used"]), "Y" if str(r["muted"]).upper() == "Y" else "N")))
    reports.append(ru)
    return reports, info


# ------------------------------------------------------------------ apply / backup / rollback

def backup_path(db: Path) -> Path:
    d = db.parent / "backups"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    p, n = d / f"app.db.{stamp}.bak", 1
    while p.exists():                                              # never overwrite an earlier backup (two within one second)
        n += 1
        p = d / f"app.db.{stamp}-{n}.bak"
    return p


def make_backup(db: Path) -> Optional[Path]:
    if not db.exists():
        return None
    dest = backup_path(db)
    src = sqlite3.connect(str(db))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    os.chmod(dest, 0o600)
    return dest


def rollback(backup: Path, db: Path) -> Optional[Path]:
    """Put `backup` back as the local store. The store as it is now is saved first (path returned)."""
    if not backup.exists():
        raise FileNotFoundError(str(backup))
    safety = make_backup(db)
    src = sqlite3.connect(str(backup))
    try:
        dst = sqlite3.connect(str(db))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return safety


def apply_plan(db: Path, reports: List[TableReport]) -> Dict[str, int]:
    """One transaction. Insert-if-absent only; nothing existing is updated."""
    from ..daa_bridge import store
    store.db_path()
    conn = store._connect()                                        # creates the schema when the store is new
    done: Dict[str, int] = {}
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT user_id FROM daa_users WHERE email = ?", (IMPORT_EMAIL,)).fetchone()
        if row:
            uid = int(row[0])
        else:
            uid = int(conn.execute("INSERT INTO daa_users (email, display_name, password_hash, is_active, status, role) VALUES (?, 'Imported from the old DAA', '-', 'N', 'APPROVED', 'ANALYST')",
                                   (IMPORT_EMAIL,)).lastrowid)
        for rep in reports:
            n = 0
            for sql, p in rep.insert:
                if sql == "SKILL":
                    env, dbc, kind, slug, name, desc, scope, ver, definition, created, vs = p
                    cur = conn.execute("INSERT OR IGNORE INTO daa_skills (owner_user_id, env_code, db_code, kind, slug, name, description, scope, status, version, definition, created_at, updated_at) "
                                       "VALUES (?,?,?,?,?,?,?,?, 'archived', ?,?,?,?)", (uid, env, dbc, kind, slug, name, desc, scope, ver, definition, created, created))
                    if cur.rowcount:
                        sid = int(cur.lastrowid)
                        n += 1
                        for (vn, vdef, ck, note, vcreated) in vs:
                            conn.execute("INSERT OR IGNORE INTO daa_skill_versions (skill_id, version, definition, changed_by, change_kind, note, created_at) VALUES (?,?,?,?,?,?,?)",
                                         (sid, vn, vdef, uid, ck, note, vcreated or created))
                            done["DAA_SKILL_VERSIONS"] = done.get("DAA_SKILL_VERSIONS", 0) + 1
                elif sql == "USER_MEMORY":
                    email, kind, k, uses, fs, lu, muted = p
                    u = conn.execute("SELECT user_id FROM daa_users WHERE email = ?", (email,)).fetchone()
                    if not u:
                        continue
                    n += conn.execute("INSERT OR IGNORE INTO daa_user_memory (user_id, kind, k, uses, conversations, first_seen, last_used, muted) VALUES (?,?,?,?, '', COALESCE(?, CURRENT_TIMESTAMP), COALESCE(?, CURRENT_TIMESTAMP), ?)",
                                      (int(u[0]), kind, k, uses, fs, lu, muted)).rowcount
                else:
                    n += conn.execute(sql.replace("{import_user}", str(uid)), p).rowcount
            done[rep.name] = n + done.get(rep.name, 0) if rep.name == "DAA_SKILL_VERSIONS" else n
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return done


def audit_import(counts: Dict[str, int], backup: Optional[Path], actor: str = "bin/so") -> None:
    """A so_audit row with counts only."""
    try:
        from ..platform import store as platform_store
        platform_store.init()
        platform_store.audit("admin", "DAA_MEMORY_IMPORT", actor=actor, env=SOURCE_ENV, object_type="daa_memory", object_id="import",
                             detail={"inserted": counts, "backup": backup.name if backup else None})
    except Exception as exc:  # noqa: BLE001
        print(f"  note  the audit row could not be written ({type(exc).__name__}); the import itself is complete", file=sys.stderr)


# ------------------------------------------------------------------ output

def print_report(reports: List[TableReport], info: Dict[str, Any], apply: bool) -> None:
    print("\nTarget mapping (old DAA -> Spectrum connection):")
    for m in info["mapping"]:
        new = " + ".join(m["new"]) if m["new"] else "(none: rows for this target are skipped; add --map)"
        flag = "" if m["in_old_db"] else "   [not in the old DAA_TARGETS]"
        miss = [n for n in m["new"] if n in info["not_in_config"]]
        print(f"  {m['old']:<10} -> {new}{flag}" + (f"   NOT IN config/databases.yaml, skipped: {', '.join(miss)}" if miss else ""))
    print()
    for r in reports:
        skipped = sum(r.skipped.values())
        print(f"{r.name}  ({r.note})" if r.note else r.name)
        print(f"  rows read {r.read}   {'inserted' if apply else 'would insert'} {r.would}   duplicates skipped {r.dup}   rows skipped {skipped}" + (f"   secrets redacted {r.redacted}" if r.redacted else ""))
        for why, n in sorted(r.skipped.items(), key=lambda x: -x[1]):
            print(f"    skipped {n}: {why}")
        if r.samples:
            print("    sample keys: " + " | ".join(r.samples))
    print()


def main(argv: Optional[List[str]] = None, *, source: Optional[ReadOnlySource] = None, config_conns: Optional[set] = None, data_db: Optional[Path] = None) -> int:
    ap = argparse.ArgumentParser(prog="bin/so import-daa-memory", description="Import what the old DAA learned (read-only from the DEV Oracle database) into the local store. Dry run unless --apply.")
    ap.add_argument("--apply", action="store_true", help="write to the local store (after a backup); without it nothing is written")
    ap.add_argument("--rollback", metavar="BACKUP", help="restore the local store from a backup made by --apply")
    ap.add_argument("--map", action="append", default=[], metavar="OLD=NEW", help="target mapping override, e.g. PROD/EDW=PROD/CHARTER_PEDW+PROD/SBEDW (repeatable)")
    ap.add_argument("--source-env", default=SOURCE_ENV, help="must be DEV")
    ap.add_argument("--source-connection", default="", help="DEV connection name (default: the DEV is_metadata connection)")
    ap.add_argument("--schema", default=DEFAULT_SCHEMA)
    ap.add_argument("--include-user-memory", action="store_true", help="also bring DAA_USER_MEMORY (personal) for the users in --user-map")
    ap.add_argument("--user-map", metavar="FILE", help="lines of old_user_id=email for --include-user-memory")
    a = ap.parse_args(argv)

    from ..daa_bridge import store
    db = data_db or store.db_path()
    if a.rollback:
        safety = rollback(Path(a.rollback), db)
        print(f"Restored {db} from {a.rollback}." + (f" The store as it was is saved at {safety}." if safety else ""))
        return 0

    try:
        assert_dev_source(a.source_env)
    except SourceRefused as e:
        print(str(e), file=sys.stderr); return 2
    try:
        mapping = parse_map(a.map)
    except ValueError as e:
        print(str(e), file=sys.stderr); return 2
    if a.include_user_memory and not a.user_map:
        print("--include-user-memory needs --user-map FILE (old_user_id=email): the old users table is never read.", file=sys.stderr); return 2
    umap = parse_user_map(a.user_map) if a.user_map else {}

    if config_conns is None:
        try:
            from .. import database
            config_conns = {f"{e}/{n}".upper() for e in database.list_environments(resolve=False) for n in database._connections_of(e)}
        except Exception:  # noqa: BLE001
            config_conns = None
    own = source is None
    try:
        src = source or connect_source(a.source_connection, a.schema)
    except SourceRefused as e:
        print(str(e), file=sys.stderr); return 2
    local = Local(db)
    try:
        print(f"{'APPLY' if a.apply else 'DRY RUN'}: reading the old DAA tables from {SOURCE_ENV} (SELECT only, read-only transaction). Local store: {db}")
        reports, info = build_plan(src, local, mapping, config_conns, a.include_user_memory, umap)
    finally:
        local.close()
        if own:
            src.close()
    print_report(reports, info, a.apply)
    if not a.apply:
        print("Dry run: nothing was written. Run again with --apply to import.")
        return 0
    bak = make_backup(db)
    print(f"Backup of the local store: {bak}" if bak else "The local store did not exist yet: nothing to back up.")
    counts = apply_plan(db, reports)
    audit_import(counts, bak)
    print("Imported: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v) if any(counts.values()) else "Nothing new to import.")
    if bak:
        print(f"To undo: bin/so import-daa-memory --rollback {bak}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
