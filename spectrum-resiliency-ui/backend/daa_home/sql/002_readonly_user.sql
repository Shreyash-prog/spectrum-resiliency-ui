-- =====================================================================
-- Read-only user for the agent, to be run BY A DBA on EACH environment
-- (DEV, UAT, PROD, SANDBOX). Replace the schema list and the password.
-- =====================================================================

-- Resource limits so one bad query cannot drag the database down.
CREATE PROFILE nlq_ro_profile LIMIT
  SESSIONS_PER_USER        10
  CPU_PER_CALL             60000      -- hundredths of a second = 10 min of CPU per call (adjust)
  LOGICAL_READS_PER_CALL   5000000
  IDLE_TIME                30         -- minutes
  FAILED_LOGIN_ATTEMPTS    10
  PASSWORD_LIFE_TIME       UNLIMITED;

CREATE USER nlq_ro IDENTIFIED BY "ChangeMe_UseAStrongPassword" PROFILE nlq_ro_profile;
GRANT CREATE SESSION TO nlq_ro;

-- SELECT on the in-scope schemas only. One of these per schema in allowed_schemas.
-- Option A (Oracle 12c+): a whole schema at once.
-- GRANT READ ANY TABLE TO nlq_ro;            -- too broad; do NOT use
-- Option B (preferred): per table, generated with a loop.
BEGIN
  FOR t IN (SELECT owner, table_name FROM all_tables WHERE owner IN ('HORIZON_DQ', 'HORIZON_EH')) LOOP
    EXECUTE IMMEDIATE 'GRANT READ ON "' || t.owner || '"."' || t.table_name || '" TO nlq_ro';
  END LOOP;
  FOR v IN (SELECT owner, view_name FROM all_views WHERE owner IN ('HORIZON_DQ', 'HORIZON_EH')) LOOP
    EXECUTE IMMEDIATE 'GRANT READ ON "' || v.owner || '"."' || v.view_name || '" TO nlq_ro';
  END LOOP;
END;
/
-- Re-run the block whenever new tables are added, or create a DDL trigger / scheduled job to do it.

-- Verify (as nlq_ro):
--   SELECT COUNT(*) FROM horizon_dq.some_table;          -- works
--   UPDATE horizon_dq.some_table SET x = 1;              -- ORA-01031: insufficient privileges
--   SELECT * FROM dba_users;                             -- ORA-00942: table or view does not exist

-- PROD only: low-priority consumer group so the agent never competes with batch jobs.
-- BEGIN
--   DBMS_RESOURCE_MANAGER.SET_CONSUMER_GROUP_MAPPING(
--     attribute => DBMS_RESOURCE_MANAGER.ORACLE_USER, value => 'NLQ_RO', consumer_group => 'LOW_GROUP');
-- END;
-- /
