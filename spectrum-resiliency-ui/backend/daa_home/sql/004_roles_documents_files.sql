-- =====================================================================
-- Data Analysis Agent - v3 upgrade. Run ONCE as CHARTER on DEV EDW, after
-- 001_app_schema.sql. Safe to run in DBeaver (Execute script, Alt+X).
--
--   * user roles (ANALYST / ADMIN) and sign-up approval status
--   * documents users upload into a conversation
--   * files Claude generates for download
--   * which earlier conversations a question borrowed context from
-- =====================================================================

-- Roles and approval -------------------------------------------------------
ALTER TABLE daa_users ADD (
  role         VARCHAR2(10) DEFAULT 'ANALYST' NOT NULL,
  status       VARCHAR2(10) DEFAULT 'PENDING' NOT NULL,
  reviewed_by  NUMBER,
  reviewed_at  TIMESTAMP
);
ALTER TABLE daa_users ADD CONSTRAINT ck_daa_users_role   CHECK (role IN ('ANALYST', 'ADMIN'));
ALTER TABLE daa_users ADD CONSTRAINT ck_daa_users_status CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED'));
COMMENT ON COLUMN daa_users.role   IS 'ANALYST (default) or ADMIN (can approve sign-ups and manage users)';
COMMENT ON COLUMN daa_users.status IS 'PENDING until an admin approves; is_active mirrors APPROVED';

-- Accounts activated before this upgrade stay active.
UPDATE daa_users SET status = CASE WHEN is_active = 'Y' THEN 'APPROVED' ELSE 'PENDING' END;
COMMIT;

-- Context borrowed from other conversations ----------------------------------
ALTER TABLE daa_messages ADD (context_refs VARCHAR2(200));
COMMENT ON COLUMN daa_messages.context_refs IS 'Comma-separated conversation ids whose history was given to Claude with this question';

-- Uploaded documents --------------------------------------------------------
CREATE TABLE daa_documents (
  doc_id           NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  conversation_id  NUMBER NOT NULL REFERENCES daa_conversations (conversation_id),
  message_id       NUMBER,                              -- set once the document is sent with a question
  file_name        VARCHAR2(255) NOT NULL,
  mime_type        VARCHAR2(120),
  size_bytes       NUMBER(12) NOT NULL,
  storage_path     VARCHAR2(500) NOT NULL,              -- on the server, under uploads_dir
  text_chars       NUMBER(10) DEFAULT 0 NOT NULL,       -- extracted text length (0 = nothing readable)
  extract_status   VARCHAR2(15) DEFAULT 'READY' NOT NULL CHECK (extract_status IN ('READY','UNSUPPORTED','FAILED')),
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_docs_conv ON daa_documents (conversation_id, doc_id);
CREATE INDEX ix_daa_docs_user ON daa_documents (user_id, created_at);
COMMENT ON TABLE daa_documents IS 'Data Analysis Agent: documents users attach to a conversation (text extracted for Claude).';

-- Generated files -----------------------------------------------------------
CREATE TABLE daa_files (
  file_id          NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  conversation_id  NUMBER NOT NULL REFERENCES daa_conversations (conversation_id),
  message_id       NUMBER,                              -- the answer that produced it
  env_code         VARCHAR2(20),
  db_code          VARCHAR2(20),
  file_name        VARCHAR2(255) NOT NULL,
  kind             VARCHAR2(10) NOT NULL,               -- pdf, xlsx, csv, txt, md, sql, json, png
  size_bytes       NUMBER(12) NOT NULL,
  storage_path     VARCHAR2(500) NOT NULL,
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_files_conv ON daa_files (conversation_id, file_id);
COMMENT ON TABLE daa_files IS 'Data Analysis Agent: files Claude generated (PDF, Excel, CSV, SQL, text) for download.';

-- Admin view: sign-up queue and account overview ----------------------------
CREATE OR REPLACE VIEW daa_v_users AS
SELECT u.user_id, u.email, u.display_name, u.role, u.status, u.is_active, u.created_at, u.last_login_at,
       u.reviewed_at, r.email AS reviewed_by_email,
       CASE WHEN u.claude_token_enc IS NULL THEN 'N' ELSE 'Y' END AS has_claude_token,
       (SELECT COUNT(*) FROM daa_conversations c WHERE c.user_id = u.user_id) AS conversations,
       (SELECT COUNT(*) FROM daa_messages m WHERE m.user_id = u.user_id AND m.role = 'user') AS questions
  FROM daa_users u
  LEFT JOIN daa_users r ON r.user_id = u.reviewed_by;
