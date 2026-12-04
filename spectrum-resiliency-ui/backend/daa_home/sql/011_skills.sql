-- =====================================================================
-- Data Analysis Agent v7.3 - skills. Run ONCE as CHARTER on DEV EDW (the app schema), after 010_evaluation.sql.
-- Safe to paste into DBeaver (Execute script, Alt+X).
--
-- A skill is a saved way of answering a kind of question, written by the tool from a conversation that worked (or
-- from a plain description, after a dry run), edited in plain English, run by name, stacked in sequence. Everything
-- is JSON in these tables; nothing is a file on the server; nobody types a row by hand -- the three ways in are
-- "Save as skill" under an answer, "make this a skill" in the chat, and "New skill" on the Skills page.
-- =====================================================================

CREATE TABLE daa_skills (
  skill_id          NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner_user_id     NUMBER        NOT NULL REFERENCES daa_users (user_id),
  env_code          VARCHAR2(20)  NOT NULL,
  db_code           VARCHAR2(20)  NOT NULL,
  kind              VARCHAR2(10)  DEFAULT 'skill' NOT NULL CHECK (kind IN ('skill', 'stack')),
  slug              VARCHAR2(60)  NOT NULL,
  name              VARCHAR2(120) NOT NULL,
  description       VARCHAR2(600),
  scope             VARCHAR2(10)  DEFAULT 'private' NOT NULL CHECK (scope IN ('private', 'team', 'standard')),
  status            VARCHAR2(10)  DEFAULT 'active' NOT NULL CHECK (status IN ('active', 'archived')),
  version           NUMBER        DEFAULT 1 NOT NULL,
  definition        CLOB          NOT NULL,            -- JSON: triggers, params, steps (with SQL recipes), decisions, contract, quality, items (stacks)
  source_message_id NUMBER,                            -- the answer it was learned from (NULL when written from a description)
  forked_from       NUMBER,
  runs              NUMBER        DEFAULT 0 NOT NULL,
  grade_points      NUMBER        DEFAULT 0 NOT NULL,  -- sum of A=4 B=3 C=2 D=1 over runs (mean = grade_points / runs)
  cost_total        NUMBER(12,4)  DEFAULT 0 NOT NULL,
  last_run_at       TIMESTAMP,
  last_grade        CHAR(1),
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  updated_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  CONSTRAINT ux_daa_skills_slug UNIQUE (owner_user_id, env_code, db_code, slug)
);
CREATE INDEX ix_daa_skills_target ON daa_skills (env_code, db_code, scope, status);
COMMENT ON TABLE daa_skills IS 'Skills and stacks: the tool''s own playbooks written from conversations; private, shared with the team, or standard';

CREATE TABLE daa_skill_versions (
  skill_id          NUMBER        NOT NULL REFERENCES daa_skills (skill_id),
  version           NUMBER        NOT NULL,
  definition        CLOB          NOT NULL,
  changed_by        NUMBER,
  change_kind       VARCHAR2(10)  NOT NULL CHECK (change_kind IN ('created', 'edited', 'patched', 'restored', 'forked')),
  note              VARCHAR2(400),
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL,
  CONSTRAINT pk_daa_skill_versions PRIMARY KEY (skill_id, version)
);

CREATE TABLE daa_skill_runs (
  run_id            NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  skill_id          NUMBER        NOT NULL REFERENCES daa_skills (skill_id),
  version           NUMBER        NOT NULL,
  stack_id          NUMBER,                            -- when run as part of a stack
  user_id           NUMBER        NOT NULL,
  conversation_id   NUMBER,
  message_id        NUMBER,
  params            VARCHAR2(2000),                    -- JSON of the values used
  grade             CHAR(1),
  cost_usd          NUMBER(10,4),
  elapsed_sec       NUMBER,
  steps             NUMBER,
  steps_done        NUMBER,
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_skill_runs_skill ON daa_skill_runs (skill_id, created_at);
CREATE INDEX ix_daa_skill_runs_msg ON daa_skill_runs (message_id);

CREATE TABLE daa_skill_proposals (
  proposal_id       NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id           NUMBER        NOT NULL REFERENCES daa_users (user_id),
  kind              VARCHAR2(10)  NOT NULL CHECK (kind IN ('save', 'patch')),
  skill_id          NUMBER,
  message_id        NUMBER        NOT NULL,
  payload           CLOB          NOT NULL,            -- save: the draft definition; patch: {step, from, to, why}
  status            VARCHAR2(10)  DEFAULT 'pending' NOT NULL CHECK (status IN ('pending', 'accepted', 'dismissed')),
  created_at        TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);
CREATE INDEX ix_daa_skill_props_user ON daa_skill_proposals (user_id, status);
COMMENT ON TABLE daa_skill_proposals IS 'What the tool proposes after a run: save a recurring question as a skill, or patch a skill step from a critique finding; the person accepts or dismisses';

COMMIT;
