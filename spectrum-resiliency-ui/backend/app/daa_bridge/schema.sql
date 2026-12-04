-- The Data Analysis Agent's application tables (daa_home/sql 001-013, final state) for SQLite. Spectrum keeps them in its own
-- store (data/daa/app.db), so the DAA engine runs with NO Oracle DDL and no DBA step. Timestamps default to local time, as the
-- Oracle SYSTIMESTAMP the DAA code expects; TIMESTAMP columns come back as datetime objects.
CREATE TABLE IF NOT EXISTS daa_users (
  user_id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, password_hash TEXT NOT NULL DEFAULT '-',
  is_active TEXT NOT NULL DEFAULT 'Y' CHECK (is_active IN ('Y','N')), must_change_pwd TEXT NOT NULL DEFAULT 'N', failed_attempts INTEGER NOT NULL DEFAULT 0,
  locked_until TIMESTAMP, claude_token_enc TEXT, token_added_at TIMESTAMP, token_last_ok_at TIMESTAMP,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), last_login_at TIMESTAMP,
  role TEXT NOT NULL DEFAULT 'ANALYST' CHECK (role IN ('ANALYST','ADMIN')), status TEXT NOT NULL DEFAULT 'APPROVED' CHECK (status IN ('PENDING','APPROVED','REJECTED')),
  reviewed_by INTEGER, reviewed_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS daa_sessions (session_id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES daa_users (user_id),
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), expires_at TIMESTAMP NOT NULL, ip_address TEXT);
CREATE TABLE IF NOT EXISTS daa_targets (env_code TEXT NOT NULL, db_code TEXT NOT NULL, display_name TEXT NOT NULL, allowed_schemas TEXT NOT NULL, row_cap INTEGER NOT NULL DEFAULT 500,
  timeout_sec INTEGER NOT NULL DEFAULT 30, is_enabled TEXT NOT NULL DEFAULT 'Y', sort_order INTEGER, PRIMARY KEY (env_code, db_code));
CREATE TABLE IF NOT EXISTS daa_conversations (conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES daa_users (user_id), env_code TEXT NOT NULL, db_code TEXT NOT NULL,
  title TEXT, claude_session_id TEXT, created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  updated_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), summary TEXT, summary_upto_message_id INTEGER, session_rollovers INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_daa_conv_user ON daa_conversations (user_id, updated_at);
CREATE TABLE IF NOT EXISTS daa_messages (message_id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL REFERENCES daa_conversations (conversation_id), user_id INTEGER NOT NULL REFERENCES daa_users (user_id),
  env_code TEXT NOT NULL, db_code TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('user','assistant')), content TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), context_refs TEXT, brief TEXT, checkpoint TEXT, trace TEXT);
CREATE INDEX IF NOT EXISTS ix_daa_messages_conv ON daa_messages (conversation_id, message_id);
CREATE TABLE IF NOT EXISTS daa_query_log (query_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES daa_users (user_id), conversation_id INTEGER REFERENCES daa_conversations (conversation_id),
  env_code TEXT NOT NULL, db_code TEXT NOT NULL, sql_text TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('OK','GUARD_BLOCKED','DB_ERROR','TIMEOUT')), error_text TEXT, row_count INTEGER,
  truncated TEXT DEFAULT 'N', elapsed_ms INTEGER, executed_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  purpose TEXT, kind TEXT NOT NULL DEFAULT 'QUERY' CHECK (kind IN ('QUERY','EXTRACT','ANALYZE')), dataset_name TEXT, pinned TEXT NOT NULL DEFAULT 'N' CHECK (pinned IN ('Y','N')));
CREATE INDEX IF NOT EXISTS ix_daa_qlog_user_time ON daa_query_log (user_id, executed_at);
CREATE INDEX IF NOT EXISTS ix_daa_qlog_memory ON daa_query_log (env_code, db_code, status, executed_at);
CREATE INDEX IF NOT EXISTS ix_daa_qlog_dataset ON daa_query_log (conversation_id, dataset_name, kind, status);
CREATE TABLE IF NOT EXISTS daa_feedback (feedback_id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL REFERENCES daa_messages (message_id), user_id INTEGER NOT NULL REFERENCES daa_users (user_id),
  env_code TEXT NOT NULL, db_code TEXT NOT NULL, rating INTEGER NOT NULL CHECK (rating IN (-1, 1)), comment_text TEXT, created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')));
CREATE TABLE IF NOT EXISTS daa_reports (report_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES daa_users (user_id), conversation_id INTEGER NOT NULL REFERENCES daa_conversations (conversation_id),
  message_id INTEGER, env_code TEXT, db_code TEXT, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','BUILT')), storage_path TEXT NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), updated_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), built_at TIMESTAMP);
CREATE TABLE IF NOT EXISTS daa_documents (doc_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES daa_users (user_id), conversation_id INTEGER NOT NULL REFERENCES daa_conversations (conversation_id),
  message_id INTEGER, file_name TEXT NOT NULL, mime_type TEXT, size_bytes INTEGER NOT NULL, storage_path TEXT NOT NULL, text_chars INTEGER NOT NULL DEFAULT 0,
  extract_status TEXT NOT NULL DEFAULT 'READY' CHECK (extract_status IN ('READY','UNSUPPORTED','FAILED','IMAGE')), created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')));
CREATE TABLE IF NOT EXISTS daa_files (file_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES daa_users (user_id), conversation_id INTEGER NOT NULL REFERENCES daa_conversations (conversation_id),
  message_id INTEGER, env_code TEXT, db_code TEXT, file_name TEXT NOT NULL, kind TEXT NOT NULL, size_bytes INTEGER NOT NULL, storage_path TEXT NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), report_id INTEGER REFERENCES daa_reports (report_id));
CREATE INDEX IF NOT EXISTS ix_daa_files_conv ON daa_files (conversation_id, file_id);
CREATE TABLE IF NOT EXISTS daa_knowledge (env_code TEXT NOT NULL, db_code TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('term_table','join','date_axis','filter','measure','answer','avoid','trust')),
  k TEXT NOT NULL, payload TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 1, first_seen TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  last_used TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), last_query_id INTEGER, PRIMARY KEY (env_code, db_code, kind, k));
CREATE TABLE IF NOT EXISTS daa_decisions (decision_id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL CHECK (scope IN ('conversation','user','target')), user_id INTEGER NOT NULL REFERENCES daa_users (user_id),
  conversation_id INTEGER REFERENCES daa_conversations (conversation_id), env_code TEXT, db_code TEXT, k TEXT NOT NULL, v TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('answer','user_said','remember','assumption','correction')), message_id INTEGER, active TEXT NOT NULL DEFAULT 'Y' CHECK (active IN ('Y','N')),
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), replaced_by INTEGER);
CREATE TABLE IF NOT EXISTS daa_user_memory (user_id INTEGER NOT NULL REFERENCES daa_users (user_id), kind TEXT NOT NULL, k TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 1, conversations TEXT NOT NULL DEFAULT '',
  first_seen TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), last_used TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  muted TEXT NOT NULL DEFAULT 'N' CHECK (muted IN ('Y','N')), PRIMARY KEY (user_id, kind, k));
CREATE TABLE IF NOT EXISTS daa_memory_terms (user_id INTEGER NOT NULL, term TEXT NOT NULL, conversation_id INTEGER NOT NULL, weight REAL NOT NULL DEFAULT 1,
  last_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), PRIMARY KEY (user_id, term, conversation_id));
CREATE TABLE IF NOT EXISTS daa_evals (message_id INTEGER PRIMARY KEY REFERENCES daa_messages (message_id), conversation_id INTEGER NOT NULL, user_id INTEGER NOT NULL, env_code TEXT NOT NULL, db_code TEXT NOT NULL,
  app_version TEXT, prompt_version TEXT, profile TEXT, coverage REAL, sql_issues INTEGER NOT NULL DEFAULT 0, number_issues INTEGER NOT NULL DEFAULT 0, contract_issues INTEGER NOT NULL DEFAULT 0,
  visual_issues INTEGER NOT NULL DEFAULT 0, blocking INTEGER NOT NULL DEFAULT 0, critic_score REAL, repaired TEXT NOT NULL DEFAULT 'N', tool_calls INTEGER, elapsed_sec REAL, cost_usd REAL,
  guard_blocked INTEGER NOT NULL DEFAULT 0, budget_fit REAL, discover_hit INTEGER, questions_asked INTEGER NOT NULL DEFAULT 0, questions_answered INTEGER NOT NULL DEFAULT 0,
  memory_resumed TEXT NOT NULL DEFAULT 'N', memory_reused INTEGER NOT NULL DEFAULT 0, stopped TEXT NOT NULL DEFAULT 'N', feedback INTEGER, corrected TEXT NOT NULL DEFAULT 'N', reasked TEXT NOT NULL DEFAULT 'N',
  implicit REAL, grade TEXT, findings TEXT, created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), updated_at TIMESTAMP, thinking TEXT, memory TEXT);
CREATE TABLE IF NOT EXISTS daa_eval_cases (case_id INTEGER PRIMARY KEY AUTOINCREMENT, env_code TEXT NOT NULL, db_code TEXT NOT NULL, user_id INTEGER NOT NULL, question TEXT NOT NULL, fingerprint TEXT NOT NULL,
  source_message_id INTEGER NOT NULL, expected TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'auto', status TEXT NOT NULL DEFAULT 'active', retired_why TEXT, last_result TEXT, last_run_id INTEGER, last_run_at TIMESTAMP,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), UNIQUE (env_code, db_code, fingerprint));
CREATE TABLE IF NOT EXISTS daa_eval_runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, started_by INTEGER NOT NULL, kind TEXT NOT NULL, env_code TEXT, db_code TEXT, app_version TEXT, prompt_version TEXT,
  status TEXT NOT NULL DEFAULT 'running', cases INTEGER NOT NULL DEFAULT 0, passed INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0,
  started_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), finished_at TIMESTAMP, summary TEXT);
CREATE TABLE IF NOT EXISTS daa_links (from_kind TEXT NOT NULL, from_id INTEGER NOT NULL, to_kind TEXT NOT NULL, to_id INTEGER NOT NULL, rel TEXT NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), PRIMARY KEY (from_kind, from_id, to_kind, to_id, rel));
CREATE TABLE IF NOT EXISTS daa_skills (skill_id INTEGER PRIMARY KEY AUTOINCREMENT, owner_user_id INTEGER NOT NULL REFERENCES daa_users (user_id), env_code TEXT NOT NULL, db_code TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'skill' CHECK (kind IN ('skill','stack')), slug TEXT NOT NULL, name TEXT NOT NULL, description TEXT, scope TEXT NOT NULL DEFAULT 'private' CHECK (scope IN ('private','team','standard')),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')), version INTEGER NOT NULL DEFAULT 1, definition TEXT NOT NULL, source_message_id INTEGER, forked_from INTEGER,
  runs INTEGER NOT NULL DEFAULT 0, grade_points REAL NOT NULL DEFAULT 0, cost_total REAL NOT NULL DEFAULT 0, last_run_at TIMESTAMP, last_grade TEXT,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')), updated_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  UNIQUE (owner_user_id, env_code, db_code, slug));
CREATE TABLE IF NOT EXISTS daa_skill_versions (skill_id INTEGER NOT NULL REFERENCES daa_skills (skill_id), version INTEGER NOT NULL, definition TEXT NOT NULL, changed_by INTEGER,
  change_kind TEXT NOT NULL CHECK (change_kind IN ('created','edited','patched','restored','forked')), note TEXT, created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')),
  PRIMARY KEY (skill_id, version));
CREATE TABLE IF NOT EXISTS daa_skill_runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, skill_id INTEGER NOT NULL REFERENCES daa_skills (skill_id), version INTEGER NOT NULL, stack_id INTEGER, user_id INTEGER NOT NULL,
  conversation_id INTEGER, message_id INTEGER, params TEXT, grade TEXT, cost_usd REAL, elapsed_sec REAL, steps INTEGER, steps_done INTEGER,
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')));
CREATE TABLE IF NOT EXISTS daa_skill_proposals (proposal_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES daa_users (user_id), kind TEXT NOT NULL CHECK (kind IN ('save','patch')),
  skill_id INTEGER, message_id INTEGER NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','dismissed')),
  created_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f','now','localtime')));
CREATE VIEW IF NOT EXISTS daa_v_users AS
SELECT u.user_id, u.email, u.display_name, u.role, u.status, u.is_active, u.created_at, u.last_login_at, u.reviewed_at, r.email AS reviewed_by_email,
       CASE WHEN u.claude_token_enc IS NULL THEN 'N' ELSE 'Y' END AS has_claude_token,
       (SELECT COUNT(*) FROM daa_conversations c WHERE c.user_id = u.user_id) AS conversations,
       (SELECT COUNT(*) FROM daa_messages m WHERE m.user_id = u.user_id AND m.role = 'user') AS questions
  FROM daa_users u LEFT JOIN daa_users r ON r.user_id = u.reviewed_by;
CREATE VIEW IF NOT EXISTS daa_v_query_log AS
SELECT l.query_id, l.executed_at, u.email, l.env_code, l.db_code, l.status, l.row_count, l.truncated, l.elapsed_ms, l.error_text, l.conversation_id, l.sql_text
  FROM daa_query_log l JOIN daa_users u ON u.user_id = l.user_id;
CREATE VIEW IF NOT EXISTS daa_v_query_memory AS
SELECT query_id, env_code, db_code, kind, purpose, SUBSTR(sql_text, 1, 4000) AS sql_start, row_count, elapsed_ms, executed_at, user_id
  FROM daa_query_log WHERE status = 'OK' AND kind IN ('QUERY', 'EXTRACT');
CREATE VIEW IF NOT EXISTS daa_v_activity AS
SELECT q.message_id, q.created_at AS asked_at, u.email, u.display_name, q.env_code, q.db_code, q.conversation_id, c.title AS conversation_title,
       SUBSTR(q.content, 1, 1000) AS question, a.message_id AS answer_message_id, a.cost_usd, a.input_tokens, a.output_tokens,
       (SELECT COUNT(*) FROM daa_query_log l WHERE l.conversation_id = q.conversation_id AND l.executed_at BETWEEN q.created_at AND COALESCE(a.created_at, strftime('%Y-%m-%d %H:%M:%f','now','localtime'))) AS queries_run,
       (SELECT COUNT(*) FROM daa_query_log l WHERE l.conversation_id = q.conversation_id AND l.status = 'GUARD_BLOCKED' AND l.executed_at BETWEEN q.created_at AND COALESCE(a.created_at, strftime('%Y-%m-%d %H:%M:%f','now','localtime'))) AS queries_blocked,
       (SELECT MAX(rating) FROM daa_feedback f WHERE f.message_id = a.message_id) AS rating
  FROM daa_messages q JOIN daa_users u ON u.user_id = q.user_id JOIN daa_conversations c ON c.conversation_id = q.conversation_id
  LEFT JOIN (SELECT m.message_id, m.conversation_id, m.created_at, m.cost_usd, m.input_tokens, m.output_tokens,
                    (SELECT MAX(x.message_id) FROM daa_messages x WHERE x.conversation_id = m.conversation_id AND x.role = 'user' AND x.message_id < m.message_id) AS question_id
               FROM daa_messages m WHERE m.role = 'assistant') a ON a.question_id = q.message_id
 WHERE q.role = 'user';
-- Spectrum's own link between one of its chats and the DAA conversation that carries it (the DAA retitles its conversations).
CREATE TABLE IF NOT EXISTS so_daa_map (user_id INTEGER NOT NULL, so_conversation_id INTEGER NOT NULL, daa_conversation_id INTEGER NOT NULL, PRIMARY KEY (user_id, so_conversation_id));
