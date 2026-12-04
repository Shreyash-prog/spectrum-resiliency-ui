-- =====================================================================
-- Data Analysis Agent v7.4 - the Thinking and Memory switches. Run ONCE as CHARTER on DEV EDW (the app schema),
-- after 011_skills.sql. Safe to paste into DBeaver (Execute script, Alt+X).
--
-- Two columns on the evaluation row, nothing else: which Thinking mode and which Memory mode the run used, so the
-- scorecard can be read per mode (an office that mostly runs with Thinking off must not look as if grading stopped)
-- and so an answer made with Thinking off is counted as "not checked" rather than missing. Everything else the
-- switches need already has a home: the chat's choice is two conversation-scope rows in DAA_DECISIONS, the person's
-- default is a row in DAA_USER_MEMORY, the per-question choice is in the message's brief, the office default and
-- the per-target ceiling are in settings.yaml. Nothing is typed in by a person; nothing runs on its own.
-- =====================================================================

ALTER TABLE daa_evals ADD (thinking VARCHAR2(8), memory VARCHAR2(8));
COMMENT ON COLUMN daa_evals.thinking IS 'v7.4: off | check | deep -- what the critique layer did for this answer; grade is NULL when off (not checked)';
COMMENT ON COLUMN daa_evals.memory IS 'v7.4: off | use | learn -- what the memory engine did for this answer';
CREATE INDEX ix_daa_evals_mode ON daa_evals (env_code, db_code, thinking, created_at);

COMMIT;
