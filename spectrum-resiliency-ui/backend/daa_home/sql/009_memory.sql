-- =====================================================================
-- Data Analysis Agent v7.1 - the memory engine. Run ONCE as CHARTER on DEV EDW (the app schema),
-- after 008_knowledge.sql. Safe to paste into DBeaver (Execute script, Alt+X).
--
-- Everything here is written by the tool from what happens in conversations. Nothing is typed in by a person,
-- nothing holds database rows: checkpoints (where a stopped run was), decisions (what a conversation settled),
-- a rolling summary per conversation, pinned dataset recipes, per-user defaults learned from repetition, and a
-- term index for "like we did last month" recall. Sized for hundreds of conversations per user.
-- =====================================================================

-- 1. checkpoint: the plan state of a run, kept with the assistant message (resume after Stop / timeout / crash)
ALTER TABLE daa_messages ADD (checkpoint CLOB);
COMMENT ON COLUMN daa_messages.checkpoint IS 'JSON: work plan state (asks done/partial/not started), datasets, decisions, stop reason -- resumed by the next message';

-- 2. rolling conversation summary + session rollover bookkeeping
ALTER TABLE daa_conversations ADD (
  summary                CLOB,
  summary_upto_message_id NUMBER,
  session_rollovers      NUMBER DEFAULT 0 NOT NULL
);
COMMENT ON COLUMN daa_conversations.summary IS 'Deterministic structured summary (objects, decisions, artifacts, open items, last result); seeds a fresh Claude session after a rollover';

-- 3. decisions: facts a conversation (or a person, or a target) settled -- from answers, explicit "remember", corrections
CREATE TABLE daa_decisions (
  decision_id      NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  scope            VARCHAR2(12)  NOT NULL CHECK (scope IN ('conversation', 'user', 'target')),
  user_id          NUMBER        NOT NULL REFERENCES daa_users (user_id),
  conversation_id  NUMBER        REFERENCES daa_conversations (conversation_id),
  env_code         VARCHAR2(20),
  db_code          VARCHAR2(20),
  k                VARCHAR2(200) NOT NULL,            -- normalised key: 'date column', 'exclusions', 'window', 'format' ...
  v                VARCHAR2(2000) NOT NULL,           -- the value in words: 'LOAD_DT', 'exclude ACCT_TYPE = TEST'
  source           VARCHAR2(20)  NOT NULL CHECK (source IN ('answer', 'user_said', 'remember', 'assumption', 'correction')),
  message_id       NUMBER,
  active           CHAR(1) DEFAULT 'Y' NOT NULL CHECK (active IN ('Y', 'N')),
  created_at       TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  replaced_by      NUMBER
);
CREATE INDEX ix_daa_decisions_conv ON daa_decisions (conversation_id, active, created_at);
CREATE INDEX ix_daa_decisions_user ON daa_decisions (user_id, scope, active);
COMMENT ON TABLE daa_decisions IS 'What conversations settled (date column, exclusions, window, formats...). Written by the tool from answers and corrections; latest active wins per scope';

-- 4. pinned dataset recipes: the SQL stays in daa_query_log; the pin keeps the rows for 7 days and re-hydrates them after
ALTER TABLE daa_query_log ADD (pinned CHAR(1) DEFAULT 'N' NOT NULL CHECK (pinned IN ('Y', 'N')));
CREATE INDEX ix_daa_qlog_dataset ON daa_query_log (conversation_id, dataset_name, kind, status);

-- 5. per-user defaults learned from repetition (formats, styles, question policy, windows)
CREATE TABLE daa_user_memory (
  user_id      NUMBER        NOT NULL REFERENCES daa_users (user_id),
  kind         VARCHAR2(20)  NOT NULL,              -- format | style | questions | window | sort | audience
  k            VARCHAR2(200) NOT NULL,              -- the value seen: 'xlsx', 'dark', 'no_questions', '90 days'
  uses         NUMBER        DEFAULT 1 NOT NULL,
  conversations VARCHAR2(400) DEFAULT '' NOT NULL,  -- comma list of the last conversation ids it was seen in (distinct count gates the default)
  first_seen   TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  last_used    TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  muted        CHAR(1) DEFAULT 'N' NOT NULL CHECK (muted IN ('Y', 'N')),
  CONSTRAINT pk_daa_user_memory PRIMARY KEY (user_id, kind, k)
);
COMMENT ON TABLE daa_user_memory IS 'How a person usually wants things, counted from their own requests; a default once seen 3+ times in 2+ conversations; muted = the person said forget it';

-- 6. term index for cross-conversation recall (no files, no Oracle Text needed)
CREATE TABLE daa_memory_terms (
  user_id          NUMBER        NOT NULL,
  term             VARCHAR2(60)  NOT NULL,
  conversation_id  NUMBER        NOT NULL,
  weight           NUMBER(8,3)   DEFAULT 1 NOT NULL,
  last_at          TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  CONSTRAINT pk_daa_memory_terms PRIMARY KEY (user_id, term, conversation_id)
);
CREATE INDEX ix_daa_memory_terms_conv ON daa_memory_terms (conversation_id);
COMMENT ON TABLE daa_memory_terms IS 'Inverted index of question / artifact terms per conversation, for "like we did last month" recall within a person''s own conversations';

-- 7. knowledge engine: answer memory and negative memory
ALTER TABLE daa_knowledge DROP CONSTRAINT ck_daa_knowledge_kind;
ALTER TABLE daa_knowledge ADD CONSTRAINT ck_daa_knowledge_kind
  CHECK (kind IN ('term_table', 'join', 'date_axis', 'filter', 'measure', 'answer', 'avoid'));

COMMIT;
