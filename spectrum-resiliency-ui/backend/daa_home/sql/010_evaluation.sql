-- =====================================================================
-- Data Analysis Agent v7.2 - critique layer, evaluation layer, harness. Run ONCE as CHARTER on DEV EDW
-- (the app schema), after 009_memory.sql. Safe to paste into DBeaver (Execute script, Alt+X).
--
-- Everything here is written by the tool from what happens in runs. Nothing is typed in by a person, nothing holds
-- database rows. The only file effect of v7.2 is the opposite of adding files: run journals are deleted once a run
-- is no longer attachable, because the compact trace of every run now lives in DAA_MESSAGES.TRACE.
-- =====================================================================

-- 1. the trace of a run: every tool call with timing, outcome and a short summary (replaces keeping run journals)
ALTER TABLE daa_messages ADD (trace CLOB);
COMMENT ON COLUMN daa_messages.trace IS 'JSON: compact tool-call trace of the run that produced this answer (tool, args hash, ms, ok, summary, shadow results); capped ~200 KB';

-- 2. one evaluation per answer: critic counts, run economics, signals, the grade, and the itemised findings
CREATE TABLE daa_evals (
  message_id        NUMBER        PRIMARY KEY REFERENCES daa_messages (message_id),
  conversation_id   NUMBER        NOT NULL,
  user_id           NUMBER        NOT NULL,
  env_code          VARCHAR2(20)  NOT NULL,
  db_code           VARCHAR2(20)  NOT NULL,
  app_version       VARCHAR2(20),
  prompt_version    VARCHAR2(16),                      -- hash of the instructions + playbooks the run used
  profile           VARCHAR2(30),                      -- orchestrator profile
  coverage          NUMBER(3,2),                       -- curation: asks covered / asks
  sql_issues        NUMBER DEFAULT 0 NOT NULL,
  number_issues     NUMBER DEFAULT 0 NOT NULL,
  contract_issues   NUMBER DEFAULT 0 NOT NULL,
  visual_issues     NUMBER DEFAULT 0 NOT NULL,
  blocking          NUMBER DEFAULT 0 NOT NULL,         -- findings severe enough for a repair run
  critic_score      NUMBER(3,2),                       -- the model critic's 0..1 (NULL when it did not run)
  repaired          CHAR(1) DEFAULT 'N' NOT NULL,
  tool_calls        NUMBER,
  elapsed_sec       NUMBER,
  cost_usd          NUMBER(10,4),
  guard_blocked     NUMBER DEFAULT 0 NOT NULL,
  budget_fit        NUMBER(5,2),                       -- tool calls used / profile max_turns
  discover_hit      NUMBER(1),                         -- 1 = the tables finally queried were in discover()'s top 5; NULL = discover not called
  questions_asked   NUMBER DEFAULT 0 NOT NULL,
  questions_answered NUMBER DEFAULT 0 NOT NULL,
  memory_resumed    CHAR(1) DEFAULT 'N' NOT NULL,
  memory_reused     NUMBER DEFAULT 0 NOT NULL,         -- reused results + answered-before + decisions applied
  stopped           CHAR(1) DEFAULT 'N' NOT NULL,
  feedback          NUMBER(1),                         -- -1 / 1 from the thumbs, NULL = none
  corrected         CHAR(1) DEFAULT 'N' NOT NULL,      -- the next message corrected this answer ("no, that's wrong ...")
  reasked           CHAR(1) DEFAULT 'N' NOT NULL,      -- the same question was asked again within the hour
  implicit          NUMBER(3,2),                       -- 0..1 from the implicit signals
  grade             CHAR(1),                           -- A B C D (deterministic formula, evaluation.grade_of)
  findings          CLOB,                              -- JSON [{critic, severity, code, text, ask, sql_index, fixed}]
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  updated_at        TIMESTAMP
);
CREATE INDEX ix_daa_evals_conv ON daa_evals (conversation_id, created_at);
CREATE INDEX ix_daa_evals_target ON daa_evals (env_code, db_code, created_at);
CREATE INDEX ix_daa_evals_user ON daa_evals (user_id, created_at);
COMMENT ON TABLE daa_evals IS 'One evaluation per answer: critic findings, run economics, implicit and explicit signals, deterministic grade. Written by the tool; the engine scorecard is computed from it';

-- 3. golden cases, built by the tool from good answers (grade A + thumbs-up, or promoted by an admin with one click)
CREATE TABLE daa_eval_cases (
  case_id           NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  env_code          VARCHAR2(20)  NOT NULL,
  db_code           VARCHAR2(20)  NOT NULL,
  user_id           NUMBER        NOT NULL,
  question          VARCHAR2(4000) NOT NULL,
  fingerprint       VARCHAR2(400) NOT NULL,
  source_message_id NUMBER        NOT NULL,
  expected          CLOB          NOT NULL,            -- JSON: tables, sql fingerprints, artifact kinds, key figures, decisions
  origin            VARCHAR2(10)  DEFAULT 'auto' NOT NULL CHECK (origin IN ('auto', 'promoted')),
  status            VARCHAR2(10)  DEFAULT 'active' NOT NULL CHECK (status IN ('active', 'retired')),
  retired_why       VARCHAR2(200),
  last_result       VARCHAR2(10),                      -- pass | fail | skipped
  last_run_id       NUMBER,
  last_run_at       TIMESTAMP,
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE UNIQUE INDEX ux_daa_eval_cases ON daa_eval_cases (env_code, db_code, fingerprint);
COMMENT ON TABLE daa_eval_cases IS 'Regression cases the tool built from its own good answers; run only when an admin presses Run (never on a schedule)';

-- 4. manual regression / replay runs
CREATE TABLE daa_eval_runs (
  run_id            NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  started_by        NUMBER        NOT NULL,
  kind              VARCHAR2(10)  NOT NULL CHECK (kind IN ('manual', 'replay')),
  env_code          VARCHAR2(20),
  db_code           VARCHAR2(20),
  app_version       VARCHAR2(20),
  prompt_version    VARCHAR2(16),
  status            VARCHAR2(10)  DEFAULT 'running' NOT NULL CHECK (status IN ('running', 'done', 'stopped', 'failed')),
  cases             NUMBER DEFAULT 0 NOT NULL,
  passed            NUMBER DEFAULT 0 NOT NULL,
  failed            NUMBER DEFAULT 0 NOT NULL,
  skipped           NUMBER DEFAULT 0 NOT NULL,
  cost_usd          NUMBER(10,4) DEFAULT 0 NOT NULL,
  started_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  finished_at       TIMESTAMP,
  summary           CLOB                               -- JSON: per case result / per engine metric deltas
);
COMMENT ON TABLE daa_eval_runs IS 'Regression runs started by an admin (manual) and deterministic replays (replay)';

-- 5. links: the conversation as a small graph (message -> query -> dataset; decision -> message; message corrects message; message -> case)
CREATE TABLE daa_links (
  from_kind         VARCHAR2(12)  NOT NULL,
  from_id           NUMBER        NOT NULL,
  to_kind           VARCHAR2(12)  NOT NULL,
  to_id             NUMBER        NOT NULL,
  rel               VARCHAR2(20)  NOT NULL,
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  CONSTRAINT pk_daa_links PRIMARY KEY (from_kind, from_id, to_kind, to_id, rel)
);
CREATE INDEX ix_daa_links_to ON daa_links (to_kind, to_id);
COMMENT ON TABLE daa_links IS 'Edges between messages, queries, datasets, decisions, evaluations and cases, written by the tool: which decision led to which SQL that fed which answer';

-- 6. knowledge engine: a trust kind (good / bad outcomes per table) used to weight the discovery boosts
ALTER TABLE daa_knowledge DROP CONSTRAINT ck_daa_knowledge_kind;
ALTER TABLE daa_knowledge ADD CONSTRAINT ck_daa_knowledge_kind
  CHECK (kind IN ('term_table', 'join', 'date_axis', 'filter', 'measure', 'answer', 'avoid', 'trust'));

COMMIT;
