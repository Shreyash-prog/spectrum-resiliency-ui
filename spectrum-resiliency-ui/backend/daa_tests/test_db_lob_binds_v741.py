"""v7.4.1: text parameters past 4 KB are bound as CLOBs explicitly (python-oracledb would bind them as LONG, which Oracle
refuses in an INSERT ... RETURNING and past 32 KB in general -- the 500 on Save Skill for a chat with many recipes)."""
import json
from types import SimpleNamespace

import oracledb

from daa import db


class _Cur:
    def __init__(self):
        self.sizes = None; self.executed = []; self.rowcount = 1
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def setinputsizes(self, **kw): self.sizes = kw
    def execute(self, sql, params): self.executed.append((sql, params))
    def var(self, t): return SimpleNamespace(getvalue=lambda: [41])


class _Conn:
    def __init__(self): self.cur = _Cur()
    def cursor(self): return self.cur


def test_big_text_is_bound_as_clob_small_text_is_not():
    conn = _Conn()
    big = json.dumps({"steps": [{"recipes": [{"sql": "SELECT " + "x, " * 3000 + "1 FROM dual"}]}]})       # > 4 KB, like a skill with recipes
    assert len(big.encode()) > db.LOB_BIND_BYTES
    sid = db.insert_returning_id(conn, "INSERT INTO daa_skills (definition, name) VALUES (:def, :n)", {"def": big, "n": "DQ pack"}, "skill_id")
    assert sid == 41 and conn.cur.sizes == {"def": oracledb.DB_TYPE_CLOB} and conn.cur.executed[0][0].endswith("RETURNING skill_id INTO :new_id")
    conn2 = _Conn()
    db.execute(conn2, "UPDATE daa_skills SET name = :n WHERE skill_id = :i", {"n": "short", "i": 41})
    assert conn2.cur.sizes is None                                                                        # nothing to type
    # multi-byte text: measured in bytes, not characters
    conn3 = _Conn()
    db.execute(conn3, "UPDATE daa_messages SET content = :c WHERE message_id = :m", {"c": "é" * 2100, "m": 1})
    assert conn3.cur.sizes == {"c": oracledb.DB_TYPE_CLOB}
