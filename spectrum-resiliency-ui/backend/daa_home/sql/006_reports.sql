-- =====================================================================
-- Data Analysis Agent - v4 upgrade (reports). Run ONCE as CHARTER on DEV EDW,
-- after 005_query_memory.sql. Safe to paste into DBeaver (Execute script, Alt+X).
--
--   * daa_reports: one row per report Claude plans/builds (content lives on disk)
--   * daa_files.report_id: which report a built file belongs to
-- =====================================================================

CREATE TABLE daa_reports (
  report_id        NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  conversation_id  NUMBER NOT NULL REFERENCES daa_conversations (conversation_id),
  message_id       NUMBER,
  env_code         VARCHAR2(20),
  db_code          VARCHAR2(20),
  title            VARCHAR2(200) NOT NULL,
  status           VARCHAR2(10) DEFAULT 'DRAFT' NOT NULL CHECK (status IN ('DRAFT', 'BUILT')),
  storage_path     VARCHAR2(500) NOT NULL,              -- JSON model on the server, under uploads_dir
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  updated_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  built_at         TIMESTAMP
);
CREATE INDEX ix_daa_reports_user ON daa_reports (user_id, updated_at);
CREATE INDEX ix_daa_reports_conv ON daa_reports (conversation_id);
COMMENT ON TABLE daa_reports IS 'Data Analysis Agent: multi-section reports Claude assembles (PDF/Excel/HTML/Markdown builds are daa_files rows).';

ALTER TABLE daa_files ADD (report_id NUMBER);
ALTER TABLE daa_files ADD CONSTRAINT fk_daa_files_report FOREIGN KEY (report_id) REFERENCES daa_reports (report_id);
CREATE INDEX ix_daa_files_report ON daa_files (report_id);
COMMENT ON COLUMN daa_files.report_id IS 'Set when the file was produced by build_report';
COMMENT ON COLUMN daa_files.kind IS 'pdf, xlsx, csv, txt, md, sql, json, html, png, jpeg, svg';

COMMIT;
