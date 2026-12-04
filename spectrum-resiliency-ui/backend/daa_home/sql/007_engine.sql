-- =====================================================================
-- Data Analysis Agent - v5 upgrade (request engine). Run ONCE as CHARTER on DEV EDW,
-- after 006_reports.sql. Safe to paste into DBeaver (Execute script, Alt+X).
--
--   * daa_documents.extract_status gains IMAGE (pictures the agent can look at)
--   * daa_messages.brief: the intake brief (JSON) kept with each question for audit
-- =====================================================================

-- replace the inline check constraint on extract_status (its name was system generated)
DECLARE
  v_name VARCHAR2(128);
BEGIN
  SELECT constraint_name INTO v_name
    FROM user_constraints
   WHERE table_name = 'DAA_DOCUMENTS' AND constraint_type = 'C'
     AND UPPER(search_condition_vc) LIKE '%EXTRACT_STATUS%IN%'
     AND ROWNUM = 1;
  EXECUTE IMMEDIATE 'ALTER TABLE daa_documents DROP CONSTRAINT ' || v_name;
EXCEPTION
  WHEN NO_DATA_FOUND THEN NULL;
END;
/
ALTER TABLE daa_documents ADD CONSTRAINT ck_daa_docs_status
  CHECK (extract_status IN ('READY', 'UNSUPPORTED', 'FAILED', 'IMAGE'));
COMMENT ON COLUMN daa_documents.mime_type IS 'MIME type of the upload, or zip:<archive>:<member path> for files expanded from a zip';

ALTER TABLE daa_messages ADD (brief CLOB);
COMMENT ON COLUMN daa_messages.brief IS 'Intake brief (JSON) prepared for this question: task types, constraints, document manifest, subject objects';

COMMIT;
