"""Oracle rejects reserved words as bind names (ORA-01745), but the demo
stand-in accepts anything - so check every bind name in the source."""
import io
import re
import tokenize
from pathlib import Path

RESERVED = set("""ACCESS ADD ALL ALTER AND ANY AS ASC AUDIT BETWEEN BY CHAR CHECK CLUSTER COLUMN COMMENT
COMPRESS CONNECT CREATE CURRENT DATE DECIMAL DEFAULT DELETE DESC DISTINCT DROP ELSE EXCLUSIVE EXISTS FILE
FLOAT FOR FROM GRANT GROUP HAVING IDENTIFIED IMMEDIATE IN INCREMENT INDEX INITIAL INSERT INTEGER INTERSECT
INTO IS LEVEL LIKE LOCK LONG MAXEXTENTS MINUS MLSLABEL MODE MODIFY NOAUDIT NOCOMPRESS NOT NOWAIT NULL NUMBER
OF OFFLINE ON ONLINE OPTION OR ORDER PCTFREE PRIOR PRIVILEGES PUBLIC RAW RENAME RESOURCE REVOKE ROW ROWID
ROWNUM ROWS SELECT SESSION SET SHARE SIZE SMALLINT START SUCCESSFUL SYNONYM SYSDATE TABLE THEN TO TRIGGER
UID UNION UNIQUE UPDATE USER VALIDATE VALUES VARCHAR VARCHAR2 VIEW WHENEVER WHERE WITH""".split())
APP = Path(__file__).resolve().parents[1] / "app"
# a bind looks like ":name" inside SQL text, after whitespace, "(" , "," or an operator
BIND = re.compile(r"(?<=[\s(,=<>+\-|]):([A-Za-z_][A-Za-z0-9_]*)\b")
# f-strings are FSTRING_MIDDLE pieces on Python 3.12+
STRINGS = {tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
SQL_HINT = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|MERGE|WHERE|VALUES)\b", re.I)


def test_no_reserved_word_bind_names():
    bad = []
    for f in APP.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type not in STRINGS:
                continue
            s = tok.string
            if not SQL_HINT.search(s):
                continue
            for name in BIND.findall(s):
                if name.upper() in RESERVED:
                    bad.append(f"{f.relative_to(APP)}: :{name}")
    assert not bad, "reserved words used as bind names: " + ", ".join(sorted(set(bad)))
