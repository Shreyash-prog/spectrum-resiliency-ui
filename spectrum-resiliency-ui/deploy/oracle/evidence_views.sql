-- Spectrum Resiliency UI: the five evidence views the Status, Incidents, Data products and File transfers pages and
-- the Analyst's playbooks read. A DBA creates them as READ-ONLY views over the real audit and DQ tables.
--
-- Column names and types are what the app expects; the FROM clauses are placeholders to replace with the real tables.
-- Create them in schema ETL_AUDIT, or in another schema and set SO_EVIDENCE_SCHEMA=<schema> in backend/.env.
-- The app's evidence connection needs SELECT on these views only. Rows that are not needed can simply be omitted
-- (e.g. no S3 deliveries: an empty view is fine).

-- One row per load run. PRODUCT_ID must match an id in config/data_products.yaml.
CREATE OR REPLACE VIEW ETL_AUDIT.LOAD_RUN_AUDIT AS
SELECT run_id            AS RUN_ID,             -- VARCHAR2: unique run identifier
       product_id        AS PRODUCT_ID,         -- VARCHAR2: data product id (data_products.yaml)
       workflow_name     AS WORKFLOW_NM,        -- VARCHAR2
       job_name          AS JOB_NM,             -- VARCHAR2
       target_table      AS TARGET_TABLE,       -- VARCHAR2: SCHEMA.TABLE loaded
       business_date     AS BUSINESS_DT,        -- DATE: the business date the run loaded
       start_time_utc    AS START_DTTM_UTC,     -- TIMESTAMP (UTC)
       end_time_utc      AS END_DTTM_UTC,       -- TIMESTAMP (UTC), NULL while running
       run_status        AS RUN_STATUS,         -- VARCHAR2: SUCCEEDED | FAILED | RUNNING
       source_rows       AS SRC_ROW_CNT,        -- NUMBER
       target_rows       AS TGT_ROW_CNT,        -- NUMBER
       rejected_rows     AS REJECT_ROW_CNT,     -- NUMBER
       load_type         AS LOAD_TYPE,          -- VARCHAR2: APPEND | TRUNCATE_RELOAD
       error_message     AS ERROR_MSG,          -- VARCHAR2: first line of the error, NULL when none
       is_rerun          AS IS_RERUN            -- VARCHAR2: Y | N
FROM   <your_audit_schema>.<load_run_audit_table>;

-- Inbound file arrivals. FEED_ID must match a feed id in data_products.yaml (upstream: [feed-...]).
CREATE OR REPLACE VIEW ETL_AUDIT.FEED_ARRIVAL AS
SELECT feed_id           AS FEED_ID,            -- VARCHAR2
       file_name         AS FILE_NM,            -- VARCHAR2
       business_date     AS BUSINESS_DT,        -- DATE
       arrived_time_utc  AS ARRIVED_DTTM_UTC,   -- TIMESTAMP (UTC)
       file_bytes        AS FILE_BYTES,         -- NUMBER
       data_rows         AS ROW_CNT_EXCL_HEADER,-- NUMBER: rows excluding header rows
       header_rows       AS HEADER_ROWS,        -- NUMBER
       status            AS STATUS              -- VARCHAR2: ARRIVED | LATE | MISSING
FROM   <your_audit_schema>.<feed_arrival_table>;

-- Files delivered to S3 (one row per part; the done file is a row with IS_DONE_FILE = 'Y').
CREATE OR REPLACE VIEW ETL_AUDIT.S3_DELIVERY AS
SELECT product_id        AS PRODUCT_ID,         -- VARCHAR2
       bucket            AS BUCKET,             -- VARCHAR2
       object_key        AS OBJECT_KEY,         -- VARCHAR2
       business_date     AS BUSINESS_DT,        -- DATE
       part_no           AS PART_NO,            -- NUMBER
       is_done_file      AS IS_DONE_FILE,       -- VARCHAR2: Y | N
       delivered_time_utc AS DELIVERED_DTTM_UTC,-- TIMESTAMP (UTC)
       data_rows         AS ROW_CNT_EXCL_HEADER,-- NUMBER
       bytes             AS BYTES               -- NUMBER
FROM   <your_audit_schema>.<s3_delivery_table>;

-- Daily DQ error counts per product and error code.
CREATE OR REPLACE VIEW ETL_AUDIT.DQ_ERROR_DAILY AS
SELECT product_id        AS PRODUCT_ID,         -- VARCHAR2
       target_table      AS TARGET_TABLE,       -- VARCHAR2
       business_date     AS BUSINESS_DT,        -- DATE
       error_code        AS ERROR_CD,           -- VARCHAR2
       error_count       AS ERR_CNT             -- NUMBER
FROM   <your_dq_schema>.<dq_error_daily_table>;

-- Sample rejected rows (a few per product and day are enough; the app reads at most 50).
CREATE OR REPLACE VIEW ETL_AUDIT.DQ_REJECT_SAMPLE AS
SELECT product_id        AS PRODUCT_ID,         -- VARCHAR2
       target_table      AS TARGET_TABLE,       -- VARCHAR2
       business_date     AS BUSINESS_DT,        -- DATE
       error_code        AS ERROR_CD,           -- VARCHAR2
       row_key           AS ROW_KEY,            -- VARCHAR2: the rejected row's key
       column_name       AS COLUMN_NM,          -- VARCHAR2
       bad_value         AS BAD_VALUE,          -- VARCHAR2
       source_system     AS SOURCE_SYSTEM,      -- VARCHAR2
       error_message     AS ERR_MSG             -- VARCHAR2
FROM   <your_dq_schema>.<dq_reject_sample_table>;

-- Grants (replace APP_USER with the evidence connection's user from config/databases.yaml):
-- GRANT SELECT ON ETL_AUDIT.LOAD_RUN_AUDIT   TO APP_USER;
-- GRANT SELECT ON ETL_AUDIT.FEED_ARRIVAL     TO APP_USER;
-- GRANT SELECT ON ETL_AUDIT.S3_DELIVERY      TO APP_USER;
-- GRANT SELECT ON ETL_AUDIT.DQ_ERROR_DAILY   TO APP_USER;
-- GRANT SELECT ON ETL_AUDIT.DQ_REJECT_SAMPLE TO APP_USER;
