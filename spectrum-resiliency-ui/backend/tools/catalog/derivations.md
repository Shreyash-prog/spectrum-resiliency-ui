# CONFIG_JSON derivation rules and naming patterns (EH + ORA2S3)

Generated from `eh_framework_2.py`, `ora2s3_export_framework_5.py` and the two config exports.
Scripts: `parse_configs.py` (export parser), `keypaths.py` (path stats), `derive.py` (single-row rules), `cross.py` (cross-row rules), `naming.py`, `build_catalog.py`.
Machine-readable rule results: `derivations.json`, `derivations_cross.json`, `naming_patterns.json`. Email addresses are written as `<email>` throughout.

Confidence = matched / applicable rows. "Applicable" leaves out rows where the rule's precondition doesn't hold.

## 1. Parse results

| Export | Rows | Valid JSON | Repaired | Unrecoverable |
|---|---|---|---|---|
| EH (`eh_config.txt`) | 42 | 37 | 1 (CONFIG_JSON wrapped in outer `"..."` + CRLF) | 4 (literal `[CLOB]` placeholder) |
| ORA2S3 (`ora2s3_config.txt`) | 165 | 116 | 10 (same outer-quote wrapping) | 39 (`[CLOB]` placeholder) |

All statistics below use the parsed rows: EH 38, ORA2S3 126 (118 TABLE_TO_S3, 8 S3_TO_S3).
Every row has IS_ACTIVE=Y and SUBJECT_AREA=CHARTER. No (WF, MAPPING, JOB) triple appears twice. The parser has to treat a row as ending at `\t<CREATE_DTTM>\t<LAST_UPD_DTTM>` because CONFIG_JSON can span many lines; some rows are single-line, and some are `[CLOB]`.

## 2. Structure and modes

**EH**: a flat set of blocks: `load, source, target, error, sp_load, analyze, abort_on_error{email}, retry, logging, lock, newrelic, dq_alert{send_records}, email, dq_sql`, plus the code-only blocks `volume_check` and `analyze.*` extras. The "mode" is `load.type`:
- `A`: automated. The window comes from the control-table START_TIME, and the job pointer advances.
- `M`: manual. Runs `load.start..load.end`. History automation is optional (`monthly_automation`, `boundary`, `monthly_batch_size`).

Granularity can be daily, weekly, monthly, adhoc, or intraday (intraday is A only).

**ORA2S3**: top-level `mode` plus one mode block, plus a top-level `purge`.

| mode | block | required sub-blocks | optional |
|---|---|---|---|
| `TABLE_TO_S3` | `table_to_s3_config` | load, source, file(format), target, runtime, aws_creds | compression, encryption, done_file, file_size, validate_file_count, data_reprocess, retry_policy, newrelic, watermark, size_unit_map |
| `S3_TO_S3` | `s3_to_s3_config` | load, source_s3, target, runtime(work_dir), aws_creds | encryption, file_routing, datetime, retry_policy, newrelic, watermark |

Inside each block, `load.type` is A/M (anything other than M behaves as A). Granularity can be adhoc, daily, weekly, monthly, hourly, or minute.

### Two TABLE_TO_S3 "families" (a useful UI preset)
| | txt / BI family (88 rows) | csv / payments-DES family (30 rows) |
|---|---|---|
| file.name_template | `<entity>_daily[_hist]_{...}.txt` | `Cox_payment_data_full_<site>_{yyyymmdd}.csv`, `*_delta_*.csv`, `persistentid_*.csv` |
| key_template | `snapshot_dt={yyyymmdd}/{filename}` | `dt={yyyymmdd}/{filename}` (or `batch_dt=`, `{filename}`) |
| done_file | `<name>.txt.done` in `<out>/encrypted` | `<name-without-ext>.done` in `<out>/compressed` |
| S3 paths | `.../data/bi/<entity>/{incremental,history}` | `.../payments/full`, `.../data/des/...`, `.../data/eio/...` |
| purge | 5 rules (encrypted, compressed, extract `*.txt`, log, bi_wrapper) | 3 rules (compressed, extract `*.csv`, log) |
| file_size block | no | yes |
| split.first_part_ind | true | false for Cox_* |

## 3. Derivation rules

### 3a. EH (38 rows)
| Rule | Confidence | Exceptions |
|---|---|---|
| `source.schema == target.schema == error.schema` (all CHARTER) | 100% | |
| `target.schema == SUBJECT_AREA` | 100% | |
| `lock.lock_dir == logging.log_dir` | 100% | |
| `dq_sql` references `source.table`, `target.partition_key`, and yields `ERROR_CODE` | 100% | |
| `load.type == M` iff WF/MAPPING/JOB contains `hist` | 100% | |
| `JOB_NM` starts `biday1rpt_` and contains `<entity>`; `WORKFLOW_NM` starts `wf_` and contains `<entity>` | 100% | |
| `error.table == "ERR_" + target.table` | 97.4% | AGENT_CONTACT_TRANSACTION_CHAT uses the truncated `ERR_AGENT_CONTACT_TRANS_CHAT` (Oracle 30-char name) |
| `abort_on_error.email.{from,to,cc,bcc} == email.{from,to,cc,bcc}` | 97.4% | 1 row (chat history) |
| `dq_alert.subject_prefix == "Horizon - B1 Day1 Reporting - EH Alert"` | 97.4% | customer_payment adds its table name |
| MAPPING_NM contains `_inc` iff load.type=A | 97.4% | dv_cust_ops (`_eh_load`) |
| `logging.log_dir == /opt/app/Informatica/logs/biday1rpt_horizon_wrapper_logs/<entity>`, where entity = MAPPING_NM `cmd_<entity>_eh...` | 94.7% | resi_subscriber_activity_se `*_hist/_inc_eh_load` mappings |
| same log_dir, with entity = lower(target.table) | 94.7% | LABOR_SNAPSHOT → `labor` |
| `source.table == target.table + "_INT"` | 92.1% | RESI_SUBSCR_ACTIVITY_SE_INT and AGENT_CONTACT_TRANS_CHAT_INT are truncated names |
| `target.partition_key == SNAPSHOT_DT` | 92.1% | ACTIVITY_AS_OF_DT ×2, TIME_KEY ×1 (history jobs) |
| Constants (100%): granularity=daily (36/38), timezone, sp_load.{mode BULK, chunk 1000000, parallel 8}, partition_mode AUTO, partition_name_template `P_{YYYYMMDD}`, retry {3,2,30,[54,60,4021,4068,3135,12541,12514]}, analyze {scope A, source AUTO, on_failure WARN, estimate 0.1, audit Y}, abort_on_error {PERCENT, 10, fail}, dq_alert.send_records "N", source.system PEDW | | |

### 3b. ORA2S3 TABLE_TO_S3 (118 rows)
Here `<entity>` is the basename of `file.output_dir`. It equals lower(source table without schema) in 98.3% of rows; the exception is LABOR_SNAPSHOT → `labor`.
| Rule | Confidence | Notes |
|---|---|---|
| `file.output_dir == /opt/app/Informatica/pc/server/infa_shared/TgtFiles/<entity>/` (trailing slash) | 100% / 98.3% vs table | |
| `runtime.lock_dir == runtime.log_dir` | 100% | |
| `runtime.log_dir == LOGROOT + <entity> + ("_" + (N+1) if JOB_NM ends "_<N>")` | 100% | shard suffix: biller_offers_hist_s3_upload_9 → `biller_offers_10` |
| log purge rule path `== LOGROOT + <entity>` (unsharded) | 100% | |
| `done_file.name_template == file.name_template + ".done"` (txt) or `stem + ".done"` (csv) | 100% when done_file.enabled; 98.3% overall | infogix_pin (disabled done file has a stale name) |
| `done_file.output_dir == output_dir + "/encrypted"` (txt) or `"/compressed"` (csv) | 97.5% | |
| `done_file.upload.key_template == every destinations[].key_template`; all destinations share one key_template | 100% | |
| key_template `snapshot_dt={yyyymmdd}/{filename}` for txt, `dt=`-style for csv | 98.3% | business_service, business_crm_account use `{filename}` |
| destinations[].aws_profile == name; name `cx-prod` ⇔ bucket `cci-edie-charter-integration-prod`, `ct-prod` ⇔ `ext-pi-cox-bi` | 100% | |
| upload_variant: cx-prod = COMPRESSED if compression else RAW; ct-prod = COMPRESSED_ENCRYPTED if encryption else same as cx | 100% | |
| `encryption.enabled == any(variant contains ENCRYPTED)`; `compression.enabled == any(variant contains COMPRESSED)` | 100% | |
| encryption.recipient is fixed by encryption.gpg_home (1:1 keyring → fingerprint) | 100% | 5 keyrings (`.gnupg_prd`, `.gnupg_dch38…`, …) |
| S3 leaf `history` iff load.type=M, else `incremental` | 100% (87 rows with those leaves) | |
| txt family: cx `s3://cci-edie-charter-integration-prod/data/bi/<entity>/<kind>`, ct `s3://ext-pi-cox-bi/data/bi/prd/<entity>/<kind>` | 94.3% | labor, business_service, dv_* differ |
| ct-prod path tail `<entity>/<kind>` == cx-prod tail | 96.6% | |
| name_template by (type, granularity): A/daily `<e>_daily_{yyyymmdd}.txt` (or `<e>_{yyyymmdd}.txt`), M/daily `<e>_daily_hist_{yyyymmdd}.txt`, M/monthly `<e>_daily_hist_{yyyymmdd_start}_{yyyymmdd_end}.txt`, A/adhoc `<e>_monthly_{yyyymm}.txt` | 100% of the txt family | strict `_daily_` for A/daily: 85.3% |
| `{yyyymmdd_start}`/`{yyyymmdd_end}` used only with weekly/monthly (the code defines them only there) | 100% | |
| `source.extra_where` present iff load.type=M | 100% | |
| M + daily: extra_where contains `DATE '<load.end>'` | 100% (38) | for monthly the snapshot date is independent (often load.end+1 or a shared snapshot) |
| load.type=A ⇒ watermark_column = SNAPSHOT_DT | 100% (41) | M uses business dates: TIME_KEY, ACTIVITY_AS_OF_DT, ACTIVITY_DT, POLL_DT, … |
| select_list contains `{expr: TO_CHAR(<watermark>,'YYYY-MM-DD'), alias: <watermark>}` | 96.6% | |
| purge.rules match the family template exactly | 99.2% | account_to_channel_map |
| extract purge glob == `"*" + ext(name_template)` | 99.2% | |
| older_than_days identical across a row's rules | 100%; value 5 in 96.8% | 14 or 200 elsewhere |
| file.format.delimiter == "|" (also for .csv) | 99.2% | |
| split.first_part_ind == false iff name starts `Cox_` | 99.2% | |
| file_size block present iff csv family | 90.7% | |
| load.type M iff names contain hist | 99.2% | org_site |
| cox_payment_data shards: MAPPING_NM `cmd_cox_payment_data_<SITE>_s3_hist` ⇒ extra_where `... AND SITE_ID = <SITE>` and name `Cox_payment_data_full_<SITE>_{yyyymmdd}.csv` | 100% (23) | |
| Constants: aws_creds.file_path, log_file_name_template `{workflow_nm}__{mapping_nm}__{job_nm}__{run_id}__{log_ts}.log`, on_error stop, retry_policy {3,2,30}, execution_type sequence, audit_targetname_template `{dest}:{filename}`, exists_behavior overwrite, manual_stage ALL_STAGES, format {utf-8, minimal, `"`, `\`, header, `\n`, null ""}, split {1 GB, header in parts}, compression gzip, purge {enabled, on_success}, validate_file_count.email {cc "", bcc "", subject "...Zero Record Alert"} | ≥99% | |

### 3c. ORA2S3 S3_TO_S3 (8 rows), all 100%
- `runtime.lock_dir == runtime.log_dir`, and `runtime.work_dir` starts with `TGTROOT + basename(log_dir)`.
- target destinations[].s3_path tail `<entity>/<kind>` == source_s3.s3_path tail (the source is cx-prod, the target is ct-prod `ext-pi-cox-bi`).
- target key_template == source key_template with `{yyyymmdd}` replaced by `{target_yyyymmdd}`.
- `file_routing.rules[].filename_pattern` starts with `<entity>_daily`. Rule name is `history_files` iff the pattern contains `_hist_`, otherwise `daily_files`.
- Constants: load.type M, transfer_mode ALL, target_partition_strategy WINDOW_DATE, unmatched_files SKIP, include_globs [`*.txt.gz`, `*.txt.done`], recovery {true, SKIP_SUCCESS, SAME_RUN}.
- Purge: download (`*.txt.gz`, `*.txt.done`), encrypted (`*.gpg`), LOGROOT/<entity> (`*.log`), LOGROOT/bi_wrapper (`*.log`).
- The sibling's cx-prod path is the source in 3 of the 5 rows where a sibling could be compared (60%).

### 3d. Cross-framework (EH ↔ ORA2S3)
| Rule | Confidence |
|---|---|
| ORA source.table == EH `target.schema + "." + target.table` (the export reads the table EH loads) | 100% (36 EH rows with an export) |
| EH log entity == ORA output_dir entity for the same table | 100% |
| EH target.partition_key == ORA watermark_column for the same table and same load.type | 90.9% |
| EH target tables that also have a TABLE_TO_S3 export | 25 of 27 tables (AGENT_LABOR_MANAGEMENT and BUSINESS_SALES_PERFORMANCE exports are `[CLOB]` rows) |

### 3e. Rejected or weak hypotheses (<80%, not attached in the catalogs)
- key prefix derived from watermark_column: 40–53%. The family (txt vs csv) explains it instead.
- `done_file.output_dir == out/encrypted` unconditionally: 77%.
- S3 path contains lower(table): 75%.
- extra_where date == load.end for all M rows: 64%.
- watermark == first select alias: 64%.
- fetch_size from column count: 49%.
- validate_file_count present iff type: 32%. It is mostly present on recently updated M/txt rows.
- JOB_NM == `biday1rpt_` + MAPPING_NM minus `cmd_`: 45% exact. The token multiset matches in 36 of 42 EH rows.
- Granularity monthly ⇔ `_hist_` in name: 89%. The 13 M/daily history rows use `_daily_hist_{yyyymmdd}`.

## 4. Dead and absent keys
**Present in configs but never read by code (dead):**
- EH `dq_alert.top_n` (26 rows). The code reads `dq_alert.send_records.top_n`.
- EH `dq_alert.send_records` is the scalar `"N"` in every row. The code only accepts an object, so the scalar reads as disabled (the same effect).
- ORA `*.encryption.type` (126 rows). Encryption is always gpg.
- ORA `s3_to_s3_config.runtime.pipeline(.max_workers)` (8 rows). Only TABLE_TO_S3 reads it.
- ORA `table_to_s3_config.validate_file_count.alert` (1 row). Probably a typo for `action`, so WARN applies.

**Read by code but absent from every config** (46 EH, 76 ORA paths; see `status: read_by_code_absent_in_configs` in the catalogs). Examples:
- EH: the whole `volume_check.*` block, `load.lag_days`, `load.history_months`, `source.extra_where`, `lock.stale_minutes`, `send_records.{enabled,file_format,top_n}`, `email.smtp_*` (parsed but unused), `analyze.{since_days,subpartitions,degree,max_partitions,timeout_seconds}`, `DQ_SQL` alias.
- ORA:
  - `load.{timezone, interval_minutes, cap_mode, lag_days, lag_intervals, bootstrap_start_mode, week_start, max_windows_per_run}`
  - `runtime.{stale_minutes, recovery.* (TABLE_TO_S3), count_excludes_header, pipeline.max_workers (TABLE_TO_S3)}`
  - `newrelic.enabled`, `watermark.enabled`
  - legacy single-destination `target.{s3_path,key_template,exists_behavior,audit_status_on_skip}`
  - `destinations[].{enabled, done_file override}`
  - `source.{window_column, order_by, select_columns}`
  - `size_unit_map`, S3_TO_S3 `datetime.filename_patterns`, `file_routing.rules[].date_range`

## 5. Code quirks that matter for a form UI
- EH `abort_on_error.enabled` and `abort_on_error.email.enabled` are tested with `str(v).lower() in ("true")`, which is a substring test. `"Y"` does not enable them, and `""` does. The UI should emit a JSON boolean.
- EH `dq_alert.enabled`, `newrelic.enabled`, and `volume_check.enabled` accept true/1/y/yes. `analyze.*` flags accept Y/yes/true/1.
- EH history automation rewrites `load.start`, `load.end`, `load.monthly_automation`, and `analyze.enabled` in the stored CONFIG_JSON. ORA month automation and `data_reprocess.enabled` also self-rewrite. The UI should expect server-side edits.
- ORA `validate_file_count`, when the block is absent, defaults to enabled with action WARN.
- ORA `source.validate_select_list` defaults to TRUE in code, although the docstring says False.
- ORA `purge` lives at the top level (the docstring says `runtime.purge`).
- ORA `runtime.on_error` and `load.granularity` must be present even though defaults are applied (`require_config`).
- ORA `runtime.recovery.scope` is read but changes nothing.

## 6. Naming patterns (WORKFLOW_NM / MAPPING_NM / JOB_NM)
`<x>` is the entity: lower(target table), except LABOR_SNAPSHOT → `labor`. `_<N>` is a shard index.

**EH (42 rows)**
- WORKFLOW_NM:
  - `wf_charter_cdm_<x>_inc_load` (16)
  - `wf_charter_<x>_inc_load` / `_inc` / `_hist` (4 each)
  - `wf_charter_cdm_<x>_hist_load` (4)
  - `wf_<x>_inc` (2)
  - 14 patterns in total
- MAPPING_NM:
  - `cmd_<x>_eh_inc` (26) ⇒ load.type A
  - `cmd_<x>_eh_hist` (11) ⇒ load.type M
  - rare: `cmd_<x>_eh_load`, `cmd_<x>_{hist,inc}_eh_load`, `cmd_<x>_eh<N>`
- JOB_NM:
  - `biday1rpt_<x>_eh_inc` (12), `biday1rpt_<x>_inc_eh` (9), `biday1rpt_<x>_eh_hist` (7), `biday1rpt_<x>_eh` (5), `biday1rpt_<x>_hist_eh` (3)
  - when MAPPING_NM is `*_eh_load`, the JOB_NM keeps `cmd_`: `biday1rpt_cmd_<x>_..._eh_load`
  - JOB_NM is `biday1rpt_` + the MAPPING_NM tokens (minus `cmd`) with the inc/hist/eh tokens reordered. The token multiset matches in 36 of 42 rows.

**ORA2S3 (165 rows)**
- WORKFLOW_NM:
  - `wf_charter_<x>_hist` (27), `wf_charter_cdm_<x>_inc_load` (22), `wf_<x>_hist` (17), `wf_charter_<x>_hist_<N>` (16), `wf_charter_cdm_<x>_history_load` (14)
  - S3_TO_S3 rows reuse their TABLE_TO_S3 sibling's MAPPING_NM and JOB_NM, and the WORKFLOW_NM gets a suffix `_s3tos3`, `_s32s3`, or `_s3_s3` (8 of 8). This is why JOB_NM alone is not unique.
  - The 23 cox_payment_data site shards share one WORKFLOW_NM and one JOB_NM and differ only in MAPPING_NM `cmd_cox_payment_data_<SITE>_s3_hist`.
- MAPPING_NM:
  - `cmd_<x>_s3_upload` (34), `cmd_<x>_s3_upload_hist` (23), `cmd_<x>_s3_upload_inc` (22), `cmd_<x>_s3_upload_hist_<N>` (22)
  - 44 patterns in total
- JOB_NM:
  - `biday1rpt_<x>_s3_upload_hist` (43), `biday1rpt_<x>_s3_upload` (28), `biday1rpt_<x>_hist_s3_upload_<N>` (16), `biday1rpt_<x>_history_s3_upload` (15), `biday1rpt_<x>_s3_upload_inc` (11)
- Always: MAPPING_NM starts with `cmd_`, JOB_NM starts with `biday1rpt_`, and both contain `_s3` (100%). JOB_NM contains `<x>` in 97.5% of rows (exceptions: `cpe` for customer_premises_equipment, business_service).
- History shards `_<N>` map to log_dir `<x>_<N+1>` (the unsuffixed job is shard 1) and split load.start..end into consecutive 2-month ranges (biller_offers).
- Across EH and ORA2S3, `<x>` is the same for the same table (100%). The EH workflow `wf_..._<x>_inc*` pairs with the ORA workflow `wf_..._<x>_inc_load` / `_hist`.

**Suggested UI generation (≥95% rules):** given the entity, table, and load type, the UI can pre-fill:
- error/source tables
- log and lock dirs
- output_dir and name_template
- done_file name, dir, and key
- S3 paths
- key_template
- upload variants
- purge rules
- the WF/MAPPING/JOB names (`wf_charter_cdm_<x>_{inc_load|hist_load}`, `cmd_<x>_{eh_inc|eh_hist}`, `biday1rpt_<x>_{eh_inc|eh_hist}`, `cmd_<x>_s3_upload[_inc|_hist]`, `biday1rpt_<x>_s3_upload[_inc|_hist]`)
