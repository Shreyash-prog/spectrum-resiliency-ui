-- =====================================================================
-- Data Analysis Agent - application tables   (prefix DAA_, so they stand
-- out among CHARTER's objects)
--
-- Create ONCE, as CHARTER on DEV EDW (dedw). The single UI deployment uses
-- these tables for every environment: every row that relates to a question
-- carries ENV_CODE / DB_CODE naming the database that was queried, so an
-- admin can filter all activity by environment with DAA_V_ACTIVITY.
-- =====================================================================

CREATE TABLE daa_users (
  user_id          NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  email            VARCHAR2(254) NOT NULL,
  display_name     VARCHAR2(100) NOT NULL,
  password_hash    VARCHAR2(255) NOT NULL,            -- argon2id, never plaintext
  is_active        CHAR(1) DEFAULT 'N' NOT NULL CHECK (is_active IN ('Y','N')),
  must_change_pwd  CHAR(1) DEFAULT 'N' NOT NULL CHECK (must_change_pwd IN ('Y','N')),
  failed_attempts  NUMBER(3) DEFAULT 0 NOT NULL,
  locked_until     TIMESTAMP,
  claude_token_enc VARCHAR2(1000),                    -- Fernet ciphertext of the user's Claude Code token
  token_added_at   TIMESTAMP,
  token_last_ok_at TIMESTAMP,
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  last_login_at    TIMESTAMP,
  CONSTRAINT uq_daa_users_email UNIQUE (email)
);
COMMENT ON TABLE daa_users IS 'Data Analysis Agent: UI accounts. Passwords are argon2id hashes; Claude tokens are Fernet-encrypted.';
COMMENT ON COLUMN daa_users.claude_token_enc IS 'Encrypted with the key in the secrets cfg; decrypted only to spawn claude for this user.';

CREATE TABLE daa_sessions (
  session_id       NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  token_hash       VARCHAR2(64) NOT NULL,             -- sha256 of the cookie value
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  expires_at       TIMESTAMP NOT NULL,
  ip_address       VARCHAR2(45),
  CONSTRAINT uq_daa_sessions_token UNIQUE (token_hash)
);
CREATE INDEX ix_daa_sessions_expires ON daa_sessions (expires_at);
CREATE INDEX ix_daa_sessions_user ON daa_sessions (user_id);
COMMENT ON TABLE daa_sessions IS 'Data Analysis Agent: live UI logins (cookie token hashes).';

-- One row per ENV/DB target, mirrored from the secrets cfg at startup.
CREATE TABLE daa_targets (
  env_code         VARCHAR2(20) NOT NULL,             -- DEV, UAT, PROD
  db_code          VARCHAR2(20) NOT NULL,             -- EDW, ODS, ...
  display_name     VARCHAR2(60) NOT NULL,
  allowed_schemas  VARCHAR2(1000) NOT NULL,
  row_cap          NUMBER(5) DEFAULT 500 NOT NULL,
  timeout_sec      NUMBER(3) DEFAULT 30 NOT NULL,
  is_enabled       CHAR(1) DEFAULT 'Y' NOT NULL CHECK (is_enabled IN ('Y','N')),
  sort_order       NUMBER(3),
  CONSTRAINT pk_daa_targets PRIMARY KEY (env_code, db_code)
);
COMMENT ON TABLE daa_targets IS 'Data Analysis Agent: the databases the UI can query (env x db), mirrored from the cfg.';

CREATE TABLE daa_conversations (
  conversation_id   NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id           NUMBER NOT NULL REFERENCES daa_users (user_id),
  env_code          VARCHAR2(20) NOT NULL,            -- the ONE environment this conversation queries
  db_code           VARCHAR2(20) NOT NULL,            -- the ONE database this conversation queries
  title             VARCHAR2(200),
  claude_session_id VARCHAR2(64),                     -- Claude Code session resumed for follow-ups
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  updated_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  CONSTRAINT fk_daa_conv_target FOREIGN KEY (env_code, db_code) REFERENCES daa_targets (env_code, db_code)
);
CREATE INDEX ix_daa_conv_user ON daa_conversations (user_id, updated_at);
CREATE INDEX ix_daa_conv_target ON daa_conversations (env_code, db_code);
COMMENT ON TABLE daa_conversations IS 'Data Analysis Agent: chat threads, each pinned to one env/db.';

CREATE TABLE daa_messages (
  message_id       NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id  NUMBER NOT NULL REFERENCES daa_conversations (conversation_id),
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  env_code         VARCHAR2(20) NOT NULL,             -- stamped for direct admin queries
  db_code          VARCHAR2(20) NOT NULL,
  role             VARCHAR2(10) NOT NULL CHECK (role IN ('user','assistant')),
  content          CLOB NOT NULL,                     -- question text, or JSON content blocks for the answer
  input_tokens     NUMBER(9),
  output_tokens    NUMBER(9),
  cost_usd         NUMBER(10,6),                      -- Claude Code's client-side estimate
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_messages_conv ON daa_messages (conversation_id, message_id);
CREATE INDEX ix_daa_messages_env ON daa_messages (env_code, db_code, created_at);
COMMENT ON TABLE daa_messages IS 'Data Analysis Agent: questions and answers, stamped with env/db.';

CREATE TABLE daa_query_log (
  query_id         NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  conversation_id  NUMBER REFERENCES daa_conversations (conversation_id),
  env_code         VARCHAR2(20) NOT NULL,             -- which environment the SQL ran against
  db_code          VARCHAR2(20) NOT NULL,             -- which database
  sql_text         CLOB NOT NULL,
  status           VARCHAR2(15) NOT NULL CHECK (status IN ('OK','GUARD_BLOCKED','DB_ERROR','TIMEOUT')),
  error_text       VARCHAR2(2000),
  row_count        NUMBER(9),
  truncated        CHAR(1) DEFAULT 'N' CHECK (truncated IN ('Y','N')),
  elapsed_ms       NUMBER(9),
  executed_at      TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_qlog_user_time ON daa_query_log (user_id, executed_at);
CREATE INDEX ix_daa_qlog_env ON daa_query_log (env_code, db_code, executed_at);
CREATE INDEX ix_daa_qlog_conv ON daa_query_log (conversation_id);
COMMENT ON TABLE daa_query_log IS 'Data Analysis Agent: audit trail of every SQL that reached the guard, by user, env, db, outcome.';

CREATE TABLE daa_feedback (
  feedback_id      NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  message_id       NUMBER NOT NULL REFERENCES daa_messages (message_id),
  user_id          NUMBER NOT NULL REFERENCES daa_users (user_id),
  env_code         VARCHAR2(20) NOT NULL,
  db_code          VARCHAR2(20) NOT NULL,
  rating           NUMBER(1) NOT NULL CHECK (rating IN (-1, 1)),
  comment_text     VARCHAR2(2000),
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_feedback_msg ON daa_feedback (message_id);
COMMENT ON TABLE daa_feedback IS 'Data Analysis Agent: thumbs up/down per answer, stamped with env/db.';

-- ---------------------------------------------------------------------
-- Admin views
-- ---------------------------------------------------------------------

-- One row per question: who, which env/db, the question, the answer's cost,
-- and how many queries ran / were blocked for it.
CREATE OR REPLACE VIEW daa_v_activity AS
SELECT q.message_id,
       q.created_at                                   AS asked_at,
       u.email,
       u.display_name,
       q.env_code,
       q.db_code,
       q.conversation_id,
       c.title                                        AS conversation_title,
       DBMS_LOB.SUBSTR(q.content, 1000, 1)            AS question,
       a.message_id                                   AS answer_message_id,
       a.cost_usd,
       a.input_tokens,
       a.output_tokens,
       (SELECT COUNT(*) FROM daa_query_log l
         WHERE l.conversation_id = q.conversation_id
           AND l.executed_at BETWEEN q.created_at AND NVL(a.created_at, SYSTIMESTAMP)) AS queries_run,
       (SELECT COUNT(*) FROM daa_query_log l
         WHERE l.conversation_id = q.conversation_id AND l.status = 'GUARD_BLOCKED'
           AND l.executed_at BETWEEN q.created_at AND NVL(a.created_at, SYSTIMESTAMP)) AS queries_blocked,
       (SELECT MAX(rating) FROM daa_feedback f WHERE f.message_id = a.message_id) AS rating
  FROM daa_messages q
  JOIN daa_users u ON u.user_id = q.user_id
  JOIN daa_conversations c ON c.conversation_id = q.conversation_id
  LEFT JOIN (
        -- each assistant message paired with the user message just before it
        -- (an outer join directly to a correlated subquery is not allowed: ORA-01799)
        SELECT m.message_id, m.conversation_id, m.created_at, m.cost_usd, m.input_tokens, m.output_tokens,
               (SELECT MAX(x.message_id) FROM daa_messages x
                 WHERE x.conversation_id = m.conversation_id
                   AND x.role = 'user' AND x.message_id < m.message_id) AS question_id
          FROM daa_messages m
         WHERE m.role = 'assistant'
       ) a ON a.question_id = q.message_id
 WHERE q.role = 'user';
COMMENT ON TABLE daa_v_activity IS 'Data Analysis Agent: one row per question with user, env/db, cost and query counts.';

-- Query log with the user's email, for quick filtering by environment.
CREATE OR REPLACE VIEW daa_v_query_log AS
SELECT l.query_id, l.executed_at, u.email, l.env_code, l.db_code, l.status,
       l.row_count, l.truncated, l.elapsed_ms, l.error_text, l.conversation_id, l.sql_text
  FROM daa_query_log l
  JOIN daa_users u ON u.user_id = l.user_id;

-- Nightly housekeeping (needs CREATE JOB; scripts/purge_sessions.py from cron is the fallback).
BEGIN
  DBMS_SCHEDULER.CREATE_JOB(
    job_name        => 'DAA_PURGE_SESSIONS',
    job_type        => 'PLSQL_BLOCK',
    job_action      => 'BEGIN DELETE FROM daa_sessions WHERE expires_at < SYSTIMESTAMP; COMMIT; END;',
    repeat_interval => 'FREQ=DAILY; BYHOUR=3',
    enabled         => TRUE,
    comments        => 'Data Analysis Agent: drop expired login sessions');
END;
/
