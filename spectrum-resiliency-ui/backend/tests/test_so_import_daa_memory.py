"""bin/so import-daa-memory: a fake Oracle cursor (records every statement) and a real SQLite store."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
from pathlib import Path

import pytest

from app.tools import import_daa_memory as imp

NOW = dt.datetime(2026, 3, 1, 10, 0, 0)
CFG = {"DEV/CHARTER_DEDW", "DEV/CHARTER_HR_DODS", "QA/CHARTER_TEDW", "PROD/CHARTER_PEDW", "PROD/SBEDW"}   # CHARTER_HR_TODS / PODS are not configured


def _data():
    return {
        "DAA_TARGETS": [("DEV", "EDW", "Dev EDW"), ("UAT", "EDW", "UAT EDW"), ("PROD", "EDW", "Prod EDW"), ("DEV", "ODS", "Dev ODS"), ("UAT", "ODS", "UAT ODS"), ("PROD", "ODS", "Prod ODS"), ("DEV", "XYZ", "odd")],
        "DAA_KNOWLEDGE": [
            ("DEV", "EDW", "join", "A.T1|A.T2", '{"on": {"x": 1}}', 4, NOW, NOW),
            ("DEV", "EDW", "term_table", "revenue", '{"tables": {"A.REV": 3}}', 3, NOW, NOW),
            ("PROD", "EDW", "date_axis", "A.REV", '{"columns": {"LOAD_DT": 5}}', 5, NOW, NOW),
            ("UAT", "ODS", "answer", "q1", "password=hunter2 and more", 1, NOW, NOW),            # UAT/ODS -> QA/CHARTER_HR_TODS: not in config
            ("DEV", "XYZ", "measure", "m", "{}", 1, NOW, NOW),                                    # no mapping
            ("DEV", "EDW", "weird", "k", "{}", 1, NOW, NOW),                                      # unknown kind
        ],
        "DAA_DECISIONS": [
            (1, "target", "DEV", "EDW", "date column", "LOAD_DT", "remember", "Y", NOW),
            (2, "target", "DEV", "EDW", "window", "token: sk-ant-abcdefghijklmnop", "answer", "Y", NOW),
            (3, "user", "DEV", "EDW", "format", "xlsx", "answer", "Y", NOW),
            (4, "conversation", "DEV", "EDW", "x", "y", "answer", "Y", NOW),
        ],
        "DAA_SKILLS": [
            (10, "DEV", "EDW", "skill", "Weekly Churn", "Weekly churn", "desc", "team", 2, '{"steps": [{"sql": "select 1"}]}', NOW, NOW),
            (11, "DEV", "EDW", "skill", "mine", "Mine", "", "private", 1, "{}", NOW, NOW),
        ],
        "DAA_SKILL_VERSIONS": [(10, 1, '{"v": 1}', "created", "first", NOW), (10, 2, '{"v": 2}', "edited", "x", NOW), (11, 1, "{}", "created", "", NOW)],
        "DAA_EVAL_CASES": [("DEV", "EDW", "How many accounts?", "fp-1", '{"tables": ["A.T1"]}', "auto", "active", NOW),
                           ("DEV", "EDW", "dup", "fp-1", '{"tables": []}', "auto", "active", NOW)],
        "DAA_USER_MEMORY": [(7, "format", "xlsx", 3, NOW, NOW, "N"), (8, "mode", "memory:use", 1, NOW, NOW, "N")],
    }


COLS = {t: c for t, c in imp.ALLOWED.items()}
COUNTS = {"DAA_MEMORY_TERMS": 694, "DAA_EVALS": 53, "DAA_LINKS": 322}


class FakeCursor:
    def __init__(self, data, log):
        self.data, self.log, self.description, self._rows = data, log, [], []

    def execute(self, sql, binds=None):
        self.log.append(sql)
        s = sql.strip()
        up = s.upper()
        if up == "SET TRANSACTION READ ONLY":
            return
        m = re.match(r"SELECT COUNT\(\*\) AS N FROM \w+\.(\w+)(?: WHERE (.*))?$", s, re.I)
        if m:
            t, where = m.group(1).upper(), m.group(2)
            n = COUNTS.get(t) if t in COUNTS else len(self._filter(t, where))
            self.description, self._rows = [("N",)], [(n,)]
            return
        m = re.match(r"SELECT (.*?) FROM \w+\.(\w+)(?: WHERE (.*?))?(?: FETCH FIRST \d+ ROWS ONLY)?$", s, re.I)
        assert m, sql
        t, where = m.group(2).upper(), m.group(3)
        self.description = [(c.upper(),) for c in COLS[t]]
        self._rows = self._filter(t, where)

    def _filter(self, t, where):
        rows = self.data.get(t, [])
        if where and "scope = 'target'" in where:
            i = COLS[t].index("scope"); return [r for r in rows if r[i] == "target"]
        if where and "scope IN ('team', 'standard')" in where:
            i = COLS[t].index("scope"); return [r for r in rows if r[i] in ("team", "standard")]
        return list(rows)

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, data=None):
        self.log = []
        self.data = data or _data()

    def cursor(self):
        return FakeCursor(self.data, self.log)

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SO_DEMO", raising=False)
    from app.daa_bridge import store as s
    s._READY.clear()
    with s.app_conn() as c:
        c.execute("SELECT 1")
    return s


def run(args, conn=None, tmp=None):
    conn = conn or FakeConn()
    from app.daa_bridge import store as s
    rc = imp.main(args, source=imp.ReadOnlySource(conn), config_conns=CFG, data_db=s.db_path())
    return rc, conn


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def count(db, sql):
    c = sqlite3.connect(str(db))
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def test_dry_run_writes_nothing(store, capsys):
    db = store.db_path()
    before = sha(db)
    rc, conn = run([])
    out = capsys.readouterr().out
    assert rc == 0 and "DRY RUN" in out and "nothing was written" in out
    assert sha(db) == before
    assert count(db, "SELECT COUNT(*) FROM daa_knowledge") == 0
    assert not (db.parent / "backups").exists()
    # the report: mapping, per-table counts, and why rows were skipped
    assert "DEV/EDW" in out and "PROD/CHARTER_PEDW + PROD/SBEDW" in out
    assert "NOT IN config/databases.yaml" in out and "CHARTER_HR_TODS" in out
    assert "no mapping for DEV/XYZ" in out and "kind 'weird' not known here" in out
    assert "rows read 6   would insert 4" in out                     # knowledge: join + term + the PROD date axis copied to BOTH PROD targets
    assert "personal or conversation-scoped (not read)" in out
    assert "private (personal; not read)" in out


def test_prod_edw_is_copied_to_both_prod_targets(store):
    run(["--apply"])
    c = sqlite3.connect(str(store.db_path()))
    rows = c.execute("SELECT env_code, db_code FROM daa_knowledge WHERE kind='date_axis'").fetchall()
    assert sorted(rows) == [("PROD", "CHARTER_PEDW"), ("PROD", "SBEDW")]


def test_apply_is_idempotent_and_backs_up(store, capsys):
    db = store.db_path()
    rc, _ = run(["--apply"])
    out = capsys.readouterr().out
    assert rc == 0 and "Backup of the local store:" in out
    bak = re.search(r"Backup of the local store: (\S+)", out).group(1)
    assert Path(bak).exists() and "app.db." in bak
    k1, d1 = count(db, "SELECT COUNT(*) FROM daa_knowledge"), count(db, "SELECT COUNT(*) FROM daa_decisions")
    assert k1 == 4 and d1 == 2                                       # join, term, date_axis x2 ; two target decisions
    assert count(db, "SELECT COUNT(*) FROM daa_eval_cases") == 1
    # skills arrive archived, owned by the import account, with their versions
    c = sqlite3.connect(str(db))
    sk = c.execute("SELECT slug, status, scope FROM daa_skills").fetchall()
    assert sk == [("weekly-churn", "archived", "team")]
    assert c.execute("SELECT COUNT(*) FROM daa_skill_versions").fetchone()[0] == 2
    c.close()
    rc, _ = run(["--apply"])
    out2 = capsys.readouterr().out
    assert rc == 0
    assert (count(db, "SELECT COUNT(*) FROM daa_knowledge"), count(db, "SELECT COUNT(*) FROM daa_decisions"), count(db, "SELECT COUNT(*) FROM daa_eval_cases"),
            count(db, "SELECT COUNT(*) FROM daa_skills"), count(db, "SELECT COUNT(*) FROM daa_skill_versions")) == (k1, d1, 1, 1, 2)
    assert "Nothing new to import." in out2


def test_never_overwrites_a_newer_local_row(store):
    db = store.db_path()
    c = sqlite3.connect(str(db))
    c.execute("INSERT INTO daa_knowledge (env_code, db_code, kind, k, payload, uses) VALUES ('DEV','CHARTER_DEDW','join','A.T1|A.T2','{\"local\": true}', 99)")
    c.commit(); c.close()
    run(["--apply"])
    c = sqlite3.connect(str(db))
    assert c.execute("SELECT payload, uses FROM daa_knowledge WHERE kind='join'").fetchone() == ('{"local": true}', 99)
    c.close()


def test_secrets_are_redacted_before_storing(store):
    run(["--apply"])
    c = sqlite3.connect(str(store.db_path()))
    stored = " ".join(r[0] for r in c.execute("SELECT v FROM daa_decisions"))
    assert "sk-ant" not in stored and "[redacted" in stored
    assert "hunter2" not in " ".join(r[0] for r in c.execute("SELECT payload FROM daa_knowledge"))
    c.close()


def test_rollback_restores(store, capsys):
    db = store.db_path()
    run(["--apply"])
    bak = re.search(r"Backup of the local store: (\S+)", capsys.readouterr().out).group(1)
    assert count(db, "SELECT COUNT(*) FROM daa_knowledge") == 4
    rc = imp.main(["--rollback", bak], data_db=db)
    assert rc == 0
    assert count(db, "SELECT COUNT(*) FROM daa_knowledge") == 0
    assert count(db, "SELECT COUNT(*) FROM daa_skills") == 0


def test_forbidden_tables_are_never_queried(store):
    conn = FakeConn()
    run(["--apply", "--include-user-memory", "--user-map", str(_user_map(store))], conn)
    joined = "\n".join(conn.log).upper()
    for t in imp.FORBIDDEN:
        assert not re.search(rf"\b{t}\b", joined), t
    assert all(s.strip().upper().startswith("SELECT ") or s.strip().upper() == "SET TRANSACTION READ ONLY" for s in conn.log)
    assert conn.log[0].upper() == "SET TRANSACTION READ ONLY"
    # only the listed tables, and the counted-only ones with COUNT(*) and nothing else
    seen = set(re.findall(r"FROM \w+\.(\w+)", joined))
    assert seen <= set(imp.ALLOWED) | set(imp.COUNT_ONLY)
    for t in imp.COUNT_ONLY:
        assert [s for s in conn.log if t in s.upper()] and all("COUNT(*)" in s.upper() for s in conn.log if t in s.upper())
    # personal decisions and private skills are filtered in the SQL, not after the read
    assert any("DAA_DECISIONS" in s.upper() and "scope = 'target'" in s for s in conn.log)
    assert any("DAA_SKILLS" in s.upper() and "scope IN ('team', 'standard')" in s for s in conn.log)


def test_the_reader_refuses_anything_else():
    r = imp.ReadOnlySource(FakeConn())
    for t in imp.FORBIDDEN:
        with pytest.raises(imp.SourceRefused):
            r.rows(t)
        with pytest.raises(imp.SourceRefused):
            r.count(t)
    with pytest.raises(imp.SourceRefused):
        r._exec("DELETE FROM CHARTER.DAA_KNOWLEDGE")
    with pytest.raises(imp.SourceRefused):
        r._exec("SELECT * FROM CHARTER.DAA_MESSAGES")


@pytest.mark.parametrize("env", ["QA", "PROD", "UAT", ""])
def test_non_dev_source_is_refused(store, env, capsys):
    rc = imp.main(["--source-env", env] if env else ["--source-env", ""], source=imp.ReadOnlySource(FakeConn()), config_conns=CFG, data_db=store.db_path())
    assert rc == 2 and "DEV" in capsys.readouterr().err
    with pytest.raises(imp.SourceRefused):
        imp.assert_dev_source("DEV", "prod-host", ["PROD-HOST"])


def test_map_override(store):
    run(["--apply", "--map", "DEV/EDW=DEV/CHARTER_HR_DODS", "--map", "DEV/XYZ=DEV/CHARTER_DEDW"])
    c = sqlite3.connect(str(store.db_path()))
    assert {r[0] for r in c.execute("SELECT db_code FROM daa_knowledge WHERE env_code='DEV'")} == {"CHARTER_HR_DODS", "CHARTER_DEDW"}     # EDW -> DODS now; XYZ -> DEDW
    c.close()
    with pytest.raises(ValueError):
        imp.parse_map(["nonsense"])
    assert imp.parse_map(["PROD/EDW=PROD/A+PROD/B"])["PROD/EDW"] == ["PROD/A", "PROD/B"]


def _user_map(store):
    p = store.db_path().parent / "um.txt"
    p.write_text("# old=email\n7=ana@example.com\n")
    return p


def test_user_memory_is_skipped_by_default(store, capsys):
    conn = FakeConn()
    run(["--apply"], conn)
    out = capsys.readouterr().out
    assert "DAA_USER_MEMORY" in out and "skipped (personal)" in out
    assert not [s for s in conn.log if "DAA_USER_MEMORY" in s.upper()]
    assert count(store.db_path(), "SELECT COUNT(*) FROM daa_user_memory") == 0


def test_user_memory_needs_the_flag_and_a_map(store, capsys):
    rc = imp.main(["--include-user-memory"], source=imp.ReadOnlySource(FakeConn()), config_conns=CFG, data_db=store.db_path())
    assert rc == 2
    # with a map: only the mapped person, whose account already exists here, is imported
    c = sqlite3.connect(str(store.db_path()))
    c.execute("INSERT INTO daa_users (email, display_name) VALUES ('ana@example.com', 'Ana')")
    c.commit(); c.close()
    run(["--apply", "--include-user-memory", "--user-map", str(_user_map(store))])
    c = sqlite3.connect(str(store.db_path()))
    assert c.execute("SELECT kind, k, conversations FROM daa_user_memory").fetchall() == [("format", "xlsx", "")]
    c.close()


def test_apply_logs_a_counts_only_audit_row(store, monkeypatch):
    seen = []
    from app.platform import store as ps
    monkeypatch.setattr(ps, "audit", lambda *a, **k: seen.append((a, k)))
    monkeypatch.setattr(ps, "init", lambda *a, **k: None)
    run(["--apply"])
    assert len(seen) == 1
    (a, k) = seen[0]
    assert a[1] == "DAA_MEMORY_IMPORT"
    detail = str(k["detail"])
    assert "inserted" in detail and "hunter2" not in detail and "revenue" not in detail


def test_apply_is_one_transaction(store, monkeypatch):
    """A failure part-way leaves nothing behind."""
    db = store.db_path()
    orig = imp.apply_plan

    def boom(db_, reports):
        reports[-2].insert.append(("INSERT INTO no_such_table VALUES (1)", ()))
        return orig(db_, reports)
    monkeypatch.setattr(imp, "apply_plan", boom)
    with pytest.raises(sqlite3.OperationalError):
        run(["--apply"])
    assert count(db, "SELECT COUNT(*) FROM daa_knowledge") == 0 and count(db, "SELECT COUNT(*) FROM daa_decisions") == 0


def test_text_is_truncated_to_the_schema_and_samples_are_short():
    long = "x" * 500
    assert len(imp.short(long)) == 60
    assert imp.redact("user/Secret1@host:1521/svc")[0] == "[redacted-connect-string]"
    assert imp.redact("Authorization: Bearer abcdefghijklmnop1234")[1] >= 1
    assert len(imp._clip(long, 400)) == 400
