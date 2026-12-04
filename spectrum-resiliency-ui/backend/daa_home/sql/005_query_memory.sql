-- Data Analysis Agent v3.2 - query memory and dataset bookkeeping.
-- Run ONCE as CHARTER on DEV EDW, after 004. Safe in DBeaver (Execute script, Alt+X).

ALTER TABLE daa_query_log ADD (
  purpose       VARCHAR2(400),
  kind          VARCHAR2(10) DEFAULT 'QUERY' NOT NULL,
  dataset_name  VARCHAR2(40)
);
ALTER TABLE daa_query_log ADD CONSTRAINT ck_daa_qlog_kind CHECK (kind IN ('QUERY', 'EXTRACT', 'ANALYZE'));
COMMENT ON COLUMN daa_query_log.purpose      IS 'What Claude said the query was for (searchable: query memory)';
COMMENT ON COLUMN daa_query_log.kind         IS 'QUERY = answered in chat; EXTRACT = stored as a dataset; ANALYZE = DuckDB over datasets';
COMMENT ON COLUMN daa_query_log.dataset_name IS 'Dataset the result was stored as, if any';
CREATE INDEX ix_daa_qlog_memory ON daa_query_log (env_code, db_code, status, executed_at);

-- Query memory: what worked on a target, newest first (the app ranks these by word overlap)
CREATE OR REPLACE VIEW daa_v_query_memory AS
SELECT query_id, env_code, db_code, kind, purpose, DBMS_LOB.SUBSTR(sql_text, 4000, 1) AS sql_start,
       row_count, elapsed_ms, executed_at, user_id
  FROM daa_query_log
 WHERE status = 'OK' AND kind IN ('QUERY', 'EXTRACT');
