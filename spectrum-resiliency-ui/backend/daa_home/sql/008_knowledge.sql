-- =====================================================================
-- Data Analysis Agent v7.0 - knowledge engine. Run ONCE as CHARTER on DEV EDW (the app schema),
-- after 007_engine.sql. Safe to paste into DBeaver (Execute script, Alt+X).
--
-- DAA_KNOWLEDGE holds what the tool learns BY ITSELF from every query that worked on a target:
-- which tables answered which business words, the joins that worked (with their ON clauses), the date columns
-- used to slice a table, the columns filtered on, the columns aggregated. Nobody edits it; the discovery engine
-- reads it to rank tables and propose joins, and counts grow with use. Payload is JSON (counts per entry).
-- =====================================================================

CREATE TABLE daa_knowledge (
  env_code       VARCHAR2(20)   NOT NULL,
  db_code        VARCHAR2(20)   NOT NULL,
  kind           VARCHAR2(20)   NOT NULL,     -- term_table | join | date_axis | filter | measure
  k              VARCHAR2(400)  NOT NULL,     -- the term, the table, or TABLE_A|TABLE_B for a join
  payload        VARCHAR2(4000) NOT NULL,     -- JSON: {"tables": {...}} | {"on": {...}} | {"columns": {...}}
  uses           NUMBER         DEFAULT 1 NOT NULL,
  first_seen     TIMESTAMP      DEFAULT SYSTIMESTAMP NOT NULL,
  last_used      TIMESTAMP      DEFAULT SYSTIMESTAMP NOT NULL,
  last_query_id  NUMBER,
  CONSTRAINT pk_daa_knowledge PRIMARY KEY (env_code, db_code, kind, k),
  CONSTRAINT ck_daa_knowledge_kind CHECK (kind IN ('term_table', 'join', 'date_axis', 'filter', 'measure'))
);
COMMENT ON TABLE  daa_knowledge IS 'Auto-learned facts per target from successful queries (discovery engine); never edited by hand';
COMMENT ON COLUMN daa_knowledge.k IS 'term (kind term_table), table SCHEMA.TABLE, or SCHEMA.A|SCHEMA.B for joins';
CREATE INDEX ix_daa_knowledge_uses ON daa_knowledge (env_code, db_code, kind, uses DESC);

COMMIT;
