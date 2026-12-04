"""SYNTHETIC Informatica PowerCenter repository (schema INFAREP) for the demo warehouse and the tests. Nothing here comes from a real repository.

Only the objects and columns the ETL lineage service reads (app/services/infa_lineage.py), with the cases it must get right:

  EDW_CUSTOMER  wf_customer_daily
                  s_m_stg_customer             (session directly in the workflow)   SRC_CUSTOMER_RAW -> STG_CUSTOMER
                  wklt_customer_dims / s_m_customer_dim (session inside a worklet)    STG_CUSTOMER -> CUSTOMER_DIM, lookup override on REF_REGION,
                                                                                     lookup (no override) on REF_SEGMENT.  Version 1 read OLD_STG_CUSTOMER.
                wf_customer_mart / s_m_customer_mart                                  CUSTOMER_DIM -> CUSTOMER_MART and CUSTOMER_MART_AUDIT (two targets)
                m_old_customer_load (deleted: its latest version is not visible)      CUSTOMER_DIM -> LEGACY_CUSTOMER
                wf_cycle / s_m_cycle_ab, s_m_cycle_ba                                 CYCLE_A -> CYCLE_B -> CYCLE_A
  EDW_HR        wf_hr_daily / s_m_employee_dim (reusable session, also in wf_hr_adhoc) HR_DUMMY_SRC with a 'Sql Query' override reading WD_EMPLOYEE_STG, WD_DEPT -> EMPLOYEE_DIM

OPB_USERS and OPB_CNX exist so the tests can prove they are refused.
"""
from __future__ import annotations

SCHEMA = "INFAREP"
LABEL = "SYNTHETIC PowerCenter repository (demo and tests only)"

DDL = """
CREATE SCHEMA IF NOT EXISTS {S};
CREATE OR REPLACE TABLE {S}.OPB_SUBJECT (SUBJ_ID INTEGER, SUBJ_NAME VARCHAR);
CREATE OR REPLACE TABLE {S}.OPB_TASK (TASK_ID INTEGER, TASK_NAME VARCHAR, TASK_TYPE INTEGER, SUBJECT_ID INTEGER, IS_VISIBLE INTEGER, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_TASK_INST (WORKFLOW_ID INTEGER, INSTANCE_ID INTEGER, TASK_ID INTEGER, TASK_TYPE INTEGER, INSTANCE_NAME VARCHAR, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_SESSION (SESSION_ID INTEGER, MAPPING_ID INTEGER, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_MAPPING (MAPPING_ID INTEGER, MAPPING_NAME VARCHAR, SUBJECT_ID INTEGER, IS_VISIBLE INTEGER, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_WIDGET_INST (MAPPING_ID INTEGER, INSTANCE_ID INTEGER, WIDGET_ID INTEGER, WIDGET_TYPE INTEGER, INSTANCE_NAME VARCHAR, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_SRC (SRC_ID INTEGER, SOURCE_NAME VARCHAR, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_TARG (TARGET_ID INTEGER, TARGET_NAME VARCHAR, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.REP_WIDGET_ATTR (WIDGET_ID INTEGER, ATTR_NAME VARCHAR, ATTR_VALUE VARCHAR, LINE_NO INTEGER, VERSION_NUMBER INTEGER, MAPPING_ID INTEGER, WIDGET_TYPE INTEGER, SESSION_TASK_ID INTEGER);
CREATE OR REPLACE TABLE {S}.REP_SESS_TBL_LOG (SUBJECT_AREA VARCHAR, WORKFLOW_NAME VARCHAR, SESSION_NAME VARCHAR, TABLE_NAME VARCHAR, START_TIME TIMESTAMP, END_TIME TIMESTAMP, SUCCESSFUL_ROWS INTEGER, SUCCESSFUL_AFFECTED_ROWS INTEGER, FAILED_ROWS INTEGER, LAST_ERROR VARCHAR, THROUGHPUT INTEGER, PARTITION_NAME VARCHAR);
CREATE OR REPLACE TABLE {S}.REP_SESS_LOG (SUBJECT_AREA VARCHAR, WORKFLOW_NAME VARCHAR, SESSION_NAME VARCHAR, MAPPING_NAME VARCHAR, ACTUAL_START TIMESTAMP, SESSION_TIMESTAMP TIMESTAMP, RUN_STATUS_CODE INTEGER, SUCCESSFUL_SOURCE_ROWS INTEGER, FAILED_SOURCE_ROWS INTEGER, SUCCESSFUL_ROWS INTEGER, FAILED_ROWS INTEGER, FIRST_ERROR_MSG VARCHAR, SESSION_ID INTEGER, WORKFLOW_RUN_ID INTEGER);
CREATE OR REPLACE TABLE {S}.REP_SESS_WIDGET_CNXS (SESSION_ID INTEGER, SESSION_VERSION_NUMBER INTEGER, INSTANCE_NAME VARCHAR, WIDGET_TYPE INTEGER, READER_WRITER_TYPE VARCHAR, CNX_NAME VARCHAR);
CREATE OR REPLACE TABLE {S}.REP_WORKFLOWS (SUBJECT_AREA VARCHAR, WORKFLOW_NAME VARCHAR, SCHEDULER_NAME VARCHAR, START_TIME TIMESTAMP, END_TIME TIMESTAMP, RUN_OPTIONS INTEGER, DELTA_VALUE INTEGER, RUN_COUNT INTEGER, WORKFLOW_IS_VALID INTEGER, WORKFLOW_LAST_SAVED VARCHAR);
CREATE OR REPLACE TABLE {S}.OPB_SWIDGINST_LOG (WORKFLOW_RUN_ID INTEGER, SESSION_ID INTEGER, INSTANCE_NAME VARCHAR, WIDGET_TYPE INTEGER, PARTITION_NAME VARCHAR, APPLIED_ROWS INTEGER, AFFECTED_ROWS INTEGER, REJECTED_ROWS INTEGER, THRUPUT INTEGER, LAST_ERR_MSG VARCHAR, START_TIME TIMESTAMP, END_TIME TIMESTAMP);
CREATE OR REPLACE TABLE {S}.REP_FLD_MAPPING (SUBJECT_AREA VARCHAR, MAPPING_NAME VARCHAR, SOURCE_NAME VARCHAR, SOURCE_FIELD_NAME VARCHAR, TARGET_NAME VARCHAR, TARGET_COLUMN_NAME VARCHAR, TRANS_EXPRESSION VARCHAR);
CREATE OR REPLACE TABLE {S}.REP_TARG_TBL_COLS (SUBJECT_AREA VARCHAR, TABLE_NAME VARCHAR, COLUMN_NAME VARCHAR, COLUMN_NUMBER INTEGER, DATA_TYPE VARCHAR);
CREATE OR REPLACE TABLE {S}.REP_SRC_TBL_FLDS (SUBJECT_AREA VARCHAR, TABLE_NAME VARCHAR, COLUMN_NAME VARCHAR, COLUMN_NUMBER INTEGER, SOURCE_TYPE VARCHAR);
CREATE OR REPLACE TABLE {S}.REP_WIDGET_INST (MAPPING_ID INTEGER, WIDGET_ID INTEGER, WIDGET_TYPE INTEGER, WIDGET_TYPE_NAME VARCHAR, INSTANCE_ID INTEGER, INSTANCE_NAME VARCHAR, VERSION_NUMBER INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_WFLOW_RUN (WORKFLOW_ID INTEGER, WORKFLOW_RUN_ID INTEGER, START_TIME TIMESTAMP, END_TIME TIMESTAMP, RUN_STATUS_CODE INTEGER);
CREATE OR REPLACE TABLE {S}.OPB_USERS (USER_ID INTEGER, USER_NAME VARCHAR, USER_PASSWD VARCHAR);
CREATE OR REPLACE TABLE {S}.OPB_CNX (OBJECT_ID INTEGER, OBJECT_NAME VARCHAR, USER_NAME VARCHAR, USER_PASSWORD VARCHAR, CONNECT_STRING VARCHAR);
CREATE OR REPLACE TABLE {S}.SYNTHETIC_NOTE (NOTE VARCHAR);
"""

SUBJECTS = [(1, "EDW_CUSTOMER"), (2, "EDW_HR")]
# (id, name, version, visible)                      sources (widget id = SRC_ID)        targets (widget id = TARGET_ID)
SRC = [(101, "SRC_CUSTOMER_RAW", 1), (102, "STG_CUSTOMER", 1), (103, "OLD_STG_CUSTOMER", 1), (104, "CUSTOMER_DIM", 1), (104, "CUSTOMER_DIM", 2), (105, "CYCLE_A", 1), (106, "CYCLE_B", 1),
       (107, "HR_DUMMY_SRC", 1), (108, "STG_CUSTOMER_OLDNAME", 1), (109, "Shortcut_to_SHARED_FEED", 1), (110, "UNUSED_SRC_DEF", 1), (111, "LABOR_HOURS_RAW", 1), (112, "LABOR_SUMMARY", 1), (113, "DUAL_SRC", 1), (114, "ROSTER_FEED", 1), (115, "PAY_FEED", 1)]
TARG = [(201, "STG_CUSTOMER", 1), (202, "CUSTOMER_DIM", 1), (203, "CUSTOMER_MART", 1), (204, "CUSTOMER_MART_AUDIT", 1), (205, "LEGACY_CUSTOMER", 1), (206, "CYCLE_B", 1), (207, "CYCLE_A", 1),
        (208, "EMPLOYEE_DIM", 1), (208, "EMPLOYEE_DIM", 2), (209, "SHARED_FEED_EXPORT", 1), (210, "LABOR_SUMMARY_INT", 1), (211, "ARCHIVE_PURGE_LIST", 1), (212, "MART_EXTRACT_FF", 1), (213, "ROSTER_INT", 1), (214, "PAY_STG", 1)]
# (mapping id, name, folder, version, visible)
MAPPINGS = [(11, "m_stg_customer", 1, 1, 1), (12, "m_customer_dim", 1, 1, 1), (12, "m_customer_dim", 1, 2, 1), (13, "m_customer_mart", 1, 1, 1),
            (14, "m_old_customer_load", 1, 1, 1), (14, "m_old_customer_load", 1, 2, 0),            # deleted: the latest version is not visible
            (15, "m_cycle_ab", 1, 1, 1), (16, "m_cycle_ba", 1, 1, 1), (17, "m_shared_feed_export", 2, 1, 1), (18, "m_labor_summary", 2, 1, 1), (19, "m_archive_purge_list", 2, 1, 1), (20, "m_mart_extract", 2, 1, 1), (22, "m_roster", 2, 1, 1), (23, "m_pay", 2, 1, 1), (21, "m_employee_dim", 2, 1, 1), (21, "m_employee_dim", 2, 2, 1), (21, "m_employee_dim", 2, 3, 1)]
# (mapping id, mapping version, instance id, widget id, widget type, instance name)   type 1 source, 2 target, 3 source qualifier, 11 lookup
INST = [(11, 1, 1, 101, 1, "SRC_CUSTOMER_RAW"), (11, 1, 2, 201, 2, "STG_CUSTOMER"), (11, 1, 3, 301, 3, "SQ_SRC_CUSTOMER_RAW"),
        (12, 1, 1, 103, 1, "OLD_STG_CUSTOMER"), (12, 1, 2, 202, 2, "CUSTOMER_DIM"),
        (12, 2, 1, 102, 1, "STG_CUSTOMER"), (12, 2, 2, 202, 2, "CUSTOMER_DIM"), (12, 2, 3, 302, 11, "LKP_REGION"), (12, 2, 4, 303, 11, "LKP_SEGMENT"),
        (13, 1, 1, 104, 1, "CUSTOMER_DIM"), (13, 1, 2, 203, 2, "CUSTOMER_MART"), (13, 1, 3, 204, 2, "CUSTOMER_MART_AUDIT"),
        (14, 1, 1, 104, 1, "CUSTOMER_DIM"), (14, 1, 2, 205, 2, "LEGACY_CUSTOMER"), (14, 2, 1, 104, 1, "CUSTOMER_DIM"), (14, 2, 2, 205, 2, "LEGACY_CUSTOMER"),
        (17, 1, 1, 109, 1, "Shortcut_to_SHARED_FEED"), (17, 1, 2, 209, 2, "SHARED_FEED_EXPORT"),
        (18, 1, 1, 111, 1, "LABOR_HOURS_RAW"), (18, 1, 2, 210, 2, "LABOR_SUMMARY_INT"),
        (22, 1, 1, 114, 1, "ROSTER_FEED"), (22, 1, 2, 213, 2, "ROSTER_INT"), (23, 1, 1, 115, 1, "PAY_FEED"), (23, 1, 2, 214, 2, "PAY_STG"),
        (19, 1, 1, 113, 1, "DUAL_SRC"), (19, 1, 2, 211, 2, "ARCHIVE_PURGE_LIST"), (19, 1, 3, 306, 3, "SQ_ARCHIVE"),
        (20, 1, 1, 113, 1, "DUAL_SRC"), (20, 1, 2, 212, 2, "MART_EXTRACT_FF"), (20, 1, 3, 307, 3, "SQ_MART"),
        (15, 1, 1, 105, 1, "CYCLE_A"), (15, 1, 2, 206, 2, "CYCLE_B"), (16, 1, 1, 106, 1, "CYCLE_B"), (16, 1, 2, 207, 2, "CYCLE_A"),
        (21, 1, 1, 107, 1, "HR_DUMMY_SRC"), (21, 1, 2, 208, 2, "EMPLOYEE_DIM"),
        (21, 3, 1, 107, 1, "HR_DUMMY_SRC"), (21, 3, 2, 208, 2, "EMPLOYEE_DIM"), (21, 3, 3, 304, 3, "SQ_EMPLOYEE")]
# (widget id, attribute, value, line, version)
ATTR = [(302, "Lookup Sql Override", "SELECT r.REGION_ID AS REGION_ID, r.REGION_NAME AS REGION_NAME FROM REFDATA.REF_REGION r WHERE r.ACTIVE_FLG = 'Y'", 1, 1),
        (303, "Lookup table name", "REF_SEGMENT", 1, 1),
        (304, "Sql Query", "SELECT e.EMPLOYEE_ID, e.FULL_NAME, d.DEPT_NAME FROM HR.WD_EMPLOYEE_STG_OLD e JOIN HR.WD_DEPT d ON d.DEPT_ID = e.DEPT_ID", 1, 1),      # an older version of the override
        (304, "Sql Query", "SELECT e.EMPLOYEE_ID, e.FULL_NAME, d.DEPT_NAME FROM HR.WD_EMPLOYEE_STG e ", 1, 2),                                                    # the latest, split over two lines
        (304, "Sql Query", "JOIN HR.WD_DEPT d ON d.DEPT_ID = e.DEPT_ID WHERE e.ACTIVE_FLG = 'Y'", 2, 2),
        (301, "Sql Query", "", 1, 1),
        # a session-level override: its widget has no instance row in the mapping, only the override row names the mapping (17, m_shared_feed_export)
        (306, "Sql Query", "SELECT x.ORDER_ID FROM ARCHIVE.ORDERS_FACT x WHERE x.LOAD_DT < SYSDATE - 400", 1, 1),      # the same table name, another schema
        (307, "Sql Query", "SELECT m.ORDER_ID, m.AMOUNT FROM CHARTER.ORDERS_FACT m", 1, 1),
        (305, "Sql Query", "SELECT f.FEED_ID, f.PAYLOAD FROM STAGING.SHARED_FEED f JOIN REFDATA.FEED_CALENDAR c ON c.FEED_DT = f.FEED_DT", 1, 1)]
# transformations that hold logic but no table: a filter and an expression in m_customer_dim (mapping 12, version 2)
LOGIC_INST = [(12, 2, 5, 308, 2001, "FIL_ACTIVE_ONLY"), (12, 2, 6, 309, 5, "EXP_CLEAN_NAME")]
LOGIC_ATTR = [(308, "Filter Condition", "ACTIVE_FLG = 'Y' AND CUSTOMER_ID IS NOT NULL", 1, 1),
              (309, "Expression", "UPPER(LTRIM(RTRIM(CUSTOMER_NAME)))", 1, 1),
              (302, "Lookup condition", "REGION_ID = IN_REGION_ID", 1, 1),
              (308, "Tracing Level", "Normal", 1, 1)]
# Target-side settings (widget id = TARGET_ID, widget type 2): (widget, attr, value, line, version, mapping, widget type, session task id)
#   m_roster (22): loads ROSTER_INT; its target post SQL moves the rows into ROSTER, which has no target definition
#   m_pay (23):    target definition PAY_STG; the SESSION sets the table name to PAY_FINAL and the prefix (schema) to FINANCE
TARGET_SIDE = [(213, "Post SQL", "INSERT INTO CHARTER.ROSTER SELECT * FROM CHARTER.ROSTER_INT", 1, 1, 22, 2, 0),
               (213, "Pre SQL", "SELECT COUNT(*) FROM CHARTER.ROSTER_AUDIT", 1, 1, 22, 2, 0),
               (214, "Target Table Name", "PAY_FINAL", 1, 1, 23, 2, 609),
               (214, "Table Name Prefix", "FINANCE", 1, 1, 23, 2, 609)]
# what the Integration Service logged: (folder, workflow, session, table, start, end, written, affected, rejected, last error)
TBL_LOG = [("EDW_CUSTOMER", "wf_customer_daily", "s_m_stg_customer", "STG_CUSTOMER", "2026-11-23 02:00:00", "2026-11-23 02:38:00", 9958, 9958, 0, "No errors encountered.", 4, "Partition #1"),
           ("EDW_CUSTOMER", "wf_customer_daily", "s_m_stg_customer", "STG_CUSTOMER", "2026-11-24 02:00:00", "2026-11-24 02:40:00", 9965, 9965, 2, "No errors encountered.", 4, "Partition #1"),
           ("EDW_CUSTOMER", "wf_customer_daily", "s_m_stg_customer", "STG_CUSTOMER", "2026-11-25 02:00:00", "2026-11-25 02:06:00", 3110, 3110, 0, "ORA-01652: unable to extend temp segment", 9, "Partition #1"),
           ("EDW_HR", "wf_roster", "s_m_roster_int", "ROSTER_INT", "2026-11-25 04:00:00", "2026-11-25 04:03:00", 512, 512, 0, "No errors encountered.", 3, "Partition #1")]
# (folder, workflow, session, mapping, start, end, status, source rows, source rejected, rows written, rows rejected, first error)
SESS_LOG = [("EDW_CUSTOMER", "wf_customer_daily", "s_m_stg_customer", "m_stg_customer", "2026-11-24 02:00:00", "2026-11-24 02:40:00", 1, 9967, 0, 9965, 2, None, 601, 9102),
            ("EDW_CUSTOMER", "wf_customer_daily", "s_m_stg_customer", "m_stg_customer", "2026-11-25 02:00:00", "2026-11-25 02:06:00", 4, 3110, 0, 3110, 0, "ORA-01652: unable to extend temp segment", 601, 9103)]
# synthetic: the scheduler of a workflow, and rows per source / target instance of the two latest runs
WORKFLOWS = [("EDW_CUSTOMER", "wf_customer_daily", "Daily_0200", "2026-01-01 02:00:00", None, 18, 86400, 0, 1, "2026-10-02 11:20:00")]
INST_LOG = [(9102, 601, "SQ_SRC_CUSTOMER_RAW", 3, "Partition #1", 9967, 9967, 0, 4, "No errors encountered.", "2026-11-24 02:00:00", "2026-11-24 02:40:00"),
            (9102, 601, "STG_CUSTOMER", 2, "Partition #1", 9965, 9965, 2, 4, "No errors encountered.", "2026-11-24 02:00:00", "2026-11-24 02:40:00"),
            (9103, 601, "SQ_SRC_CUSTOMER_RAW", 3, "Partition #1", 3110, 3110, 0, 9, "No errors encountered.", "2026-11-25 02:00:00", "2026-11-25 02:06:00"),
            (9103, 601, "STG_CUSTOMER", 2, "Partition #1", 3110, 3110, 0, 9, "ORA-01652: unable to extend temp segment", "2026-11-25 02:00:00", "2026-11-25 02:06:00")]
# (task id, name, type, folder, visible, version)          71 workflow, 70 worklet, 68 session
TASKS = [(500, "wf_customer_daily", 71, 1, 1, 1), (500, "wf_customer_daily", 71, 1, 1, 2), (510, "wklt_customer_dims", 70, 1, 1, 1), (520, "wf_customer_mart", 71, 1, 1, 1),
         (530, "wf_cycle", 71, 1, 1, 1), (540, "wf_hr_daily", 71, 2, 1, 1), (550, "wf_hr_adhoc", 71, 2, 1, 1), (560, "wf_retired", 71, 1, 1, 1), (560, "wf_retired", 71, 1, 0, 2),
         (601, "s_m_stg_customer", 68, 1, 1, 1), (602, "s_m_customer_dim", 68, 1, 1, 1), (602, "s_m_customer_dim", 68, 1, 1, 2), (603, "s_m_customer_mart", 68, 1, 1, 1),
         (604, "s_m_old_customer_load", 68, 1, 1, 1), (605, "s_m_cycle_ab", 68, 1, 1, 1), (606, "s_m_cycle_ba", 68, 1, 1, 1), (607, "s_m_employee_dim", 68, 2, 1, 1)]
SESSIONS = [(601, 11, 1), (602, 12, 1), (602, 12, 2), (603, 13, 1), (604, 14, 1), (605, 15, 1), (606, 16, 1), (607, 21, 1)]
# (parent task id, parent version, instance id, task id, task type, instance name)
TASK_INST = [(500, 1, 1, 601, 68, "s_m_stg_customer"), (500, 1, 2, 602, 68, "s_m_customer_dim_OLD_DIRECT"),          # version 1 of the workflow ran the dim session directly
             (500, 2, 1, 601, 68, "s_m_stg_customer"), (500, 2, 2, 510, 70, "wklt_customer_dims"),                  # version 2 moved it into a worklet
             (510, 1, 1, 602, 68, "s_m_customer_dim"), (520, 1, 1, 603, 68, "s_m_customer_mart"),
             (530, 1, 1, 605, 68, "s_m_cycle_ab"), (530, 1, 2, 606, 68, "s_m_cycle_ba"),
             (540, 1, 1, 607, 68, "s_m_employee_dim"), (550, 1, 1, 607, 68, "s_m_employee_dim_ADHOC"),
             (560, 1, 1, 604, 68, "s_m_old_customer_load"), (560, 2, 1, 604, 68, "s_m_old_customer_load")]
RUNS = [(500, 9001, "2026-11-21 02:00:00", "2026-11-21 02:41:00", 1), (500, 9002, "2026-11-22 02:00:00", "2026-11-22 02:39:00", 1), (520, 9003, "2026-11-22 03:00:00", "2026-11-22 03:12:00", 3),
        (540, 9004, "2026-11-22 01:00:00", "2026-11-22 01:05:00", 1)]


# (folder, mapping, source table, source field, target table, target column, expression)        field-to-field lineage, as the MX view REP_FLD_MAPPING gives it
FLD = [("EDW_CUSTOMER", "m_stg_customer", "SRC_CUSTOMER_RAW", "CUST_ID", "STG_CUSTOMER", "CUSTOMER_ID", "CUST_ID"),
       ("EDW_CUSTOMER", "m_stg_customer", "SRC_CUSTOMER_RAW", "FIRST_NM", "STG_CUSTOMER", "CUSTOMER_NAME", "LTRIM(RTRIM(FIRST_NM)) || ' ' || LTRIM(RTRIM(LAST_NM))"),
       ("EDW_CUSTOMER", "m_stg_customer", "SRC_CUSTOMER_RAW", "LAST_NM", "STG_CUSTOMER", "CUSTOMER_NAME", "LTRIM(RTRIM(FIRST_NM)) || ' ' || LTRIM(RTRIM(LAST_NM))"),
       ("EDW_CUSTOMER", "m_stg_customer", "SRC_CUSTOMER_RAW", "RGN_CD", "STG_CUSTOMER", "REGION_ID", "TO_INTEGER(RGN_CD)"),
       ("EDW_CUSTOMER", "m_customer_dim", "STG_CUSTOMER", "CUSTOMER_ID", "CUSTOMER_DIM", "CUSTOMER_KEY", "CUSTOMER_ID"),
       ("EDW_CUSTOMER", "m_customer_dim", "STG_CUSTOMER", "CUSTOMER_NAME", "CUSTOMER_DIM", "CUSTOMER_NAME", "UPPER(CUSTOMER_NAME)"),
       ("EDW_CUSTOMER", "m_customer_dim", "STG_CUSTOMER", "REGION_ID", "CUSTOMER_DIM", "REGION_NAME", ":LKP.LKP_REGION(REGION_ID)"),
       ("EDW_CUSTOMER", "m_customer_mart", "CUSTOMER_DIM", "CUSTOMER_KEY", "CUSTOMER_MART", "CUSTOMER_KEY", "CUSTOMER_KEY"),
       ("EDW_CUSTOMER", "m_customer_mart", "CUSTOMER_DIM", "REGION_NAME", "CUSTOMER_MART", "REGION_NAME", "REGION_NAME"),
       ("EDW_CUSTOMER", "m_old_customer_load", "CUSTOMER_DIM", "CUSTOMER_KEY", "LEGACY_CUSTOMER", "CUST_KEY", "CUSTOMER_KEY")]


def build(con, schema: str = SCHEMA) -> None:
    """Create and fill the synthetic repository on a DuckDB connection (idempotent)."""
    for stmt in DDL.format(S=schema).split(";"):
        if stmt.strip():
            con.execute(stmt)
    ins = lambda table, rows: con.executemany(f"INSERT INTO {schema}.{table} VALUES ({', '.join('?' * len(rows[0]))})", rows)   # noqa: E731
    ins("OPB_SUBJECT", SUBJECTS)
    ins("OPB_SRC", SRC)
    ins("OPB_TARG", TARG)
    ins("OPB_MAPPING", [(i, n, f, vis, v) for (i, n, f, v, vis) in MAPPINGS])
    ins("OPB_WIDGET_INST", [(m, i, w, t, n, v) for (m, v, i, w, t, n) in INST + LOGIC_INST])
    owner = {302: 12, 303: 12, 304: 21, 301: 11, 305: 17, 306: 19, 307: 20, 308: 12, 309: 12}
    wtype = {301: 3, 304: 3, 305: 3, 306: 3, 307: 3, 302: 11, 303: 11, 308: 2001, 309: 5}
    ins("REP_WIDGET_ATTR", [(*a, owner.get(a[0], 0), wtype.get(a[0], 3), 0) for a in ATTR + LOGIC_ATTR] + TARGET_SIDE)
    ins("REP_SESS_TBL_LOG", TBL_LOG)
    ins("REP_SESS_LOG", SESS_LOG)
    ins("REP_WORKFLOWS", WORKFLOWS)
    ins("REP_SESS_WIDGET_CNXS", [(601, 1, "SQ_SRC_CUSTOMER_RAW", 3, "Relational Reader", "ORA_CRM_SOURCE"), (601, 1, "STG_CUSTOMER", 2, "Relational Writer", "ORA_EDW_STAGE")])
    ins("OPB_SWIDGINST_LOG", INST_LOG)
    names = {1: "Source Definition", 2: "Target Definition", 3: "Source Qualifier", 11: "Lookup Procedure", 5: "Expression", 2001: "Filter"}
    ins("REP_WIDGET_INST", [(m, w, t, names.get(t, "Transformation"), i, n, v) for (m, v, i, w, t, n) in INST + LOGIC_INST])
    ins("OPB_TASK", TASKS)
    ins("OPB_SESSION", SESSIONS)
    ins("OPB_TASK_INST", [(p, i, t, ty, n, v) for (p, v, i, t, ty, n) in TASK_INST])
    ins("OPB_WFLOW_RUN", RUNS)
    ins("REP_FLD_MAPPING", FLD)
    ins("REP_TARG_TBL_COLS", [("EDW_CUSTOMER", "STG_CUSTOMER", "CUSTOMER_ID", 1, "number"), ("EDW_CUSTOMER", "STG_CUSTOMER", "CUSTOMER_NAME", 2, "varchar2"), ("EDW_CUSTOMER", "STG_CUSTOMER", "REGION_ID", 3, "number")])
    ins("REP_SRC_TBL_FLDS", [("EDW_CUSTOMER", "SRC_CUSTOMER_RAW", "CUST_ID", 1, "number"), ("EDW_CUSTOMER", "SRC_CUSTOMER_RAW", "FIRST_NM", 2, "varchar2"), ("EDW_CUSTOMER", "SRC_CUSTOMER_RAW", "LAST_NM", 3, "varchar2"),
                             ("EDW_CUSTOMER", "SRC_CUSTOMER_RAW", "RGN_CD", 4, "varchar2"), ("EDW_CUSTOMER", "STG_CUSTOMER", "CUSTOMER_ID", 1, "number")])
    ins("OPB_USERS", [(1, "Administrator", "synthetic-not-a-real-value")])
    ins("OPB_CNX", [(1, "ORA_EDW", "etl_user", "synthetic-not-a-real-value", "EDWPROD")])
    ins("SYNTHETIC_NOTE", [(LABEL,)])
