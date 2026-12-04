## Executive summary

CONTACT_DICTIONARY loaded 0 rows for business date 2026-11-20, against a normal weekday load of about 41,200 rows (the mean of the previous four Fridays, 40,870 to 41,560). The job itself finished with status SUCCESS, so the failure is silent. The upstream feed file arrived with a header and no data rows, which explains the zero. Three downstream products read this table and showed yesterday's values today. The load should be re-run once the source team resends the file.

## Scope

Scope - reading this as: why the CONTACT_DICTIONARY load for 2026-11-20 wrote no rows, and what is affected.
Tables: EH_AUDIT_LOG (run history), EH_CONFIG (pipeline definition) and CHARTER.CONTACT_DICTIONARY (the target). Filters: PRODUCT_ID = 'contact_dictionary'. Date range: 2026-10-23 to 2026-11-20, 21 business days. Environment: DEV, connection SBEDW.

## Why the load wrote zero rows

What the data shows: the run for 2026-11-20 has TARGET_COUNT = 0 and REJECT_COUNT = 0, while the 20 earlier business days range from 39,912 to 42,304 rows with a mean of 41,187 (Q-101). The drop is 100% against that base, not a partial shortfall.

How it was measured: Q-101 counts TARGET_COUNT per BUSINESS_DT from EH_AUDIT_LOG for this pipeline; Q-102 reads the stage rows of the 2026-11-20 run, which show the extract stage read 0 source rows in 4 seconds, against a usual 95 to 130 seconds.

Why it matters: the table feeds 3 downstream products (Q-104), all of which served the 2026-11-19 snapshot today, so about 41,000 contact records are one day stale.

What could explain it, most likely first:

- The source file was header-only. The extract stage read 0 rows and finished in 4 seconds (Q-102), and the file size logged was 212 bytes against a usual 6.1 MB (Q-103). {verified}
- The partition filter pointed at the wrong date. The run parameters show BUSINESS_DT = 2026-11-20, which is the expected value (Q-102), so this is unlikely. {inferred}
- The source system had no activity that day. No source-side count is readable from this account. {open}

What was ruled out: a target-side failure. The load stage reported no error and REJECT_COUNT is 0 (Q-102), and the target table still holds the 2026-11-19 rows, 41,560 of them (Q-105), so nothing was truncated or deleted.

## Method and data quality

The run history was read for 21 business days so that the comparison base is the same weekday and the surrounding weeks, not a single prior day. Row counts: 21 rows in the history result (Q-101), 4 stage rows for the failing run (Q-102). BUSINESS_DT has no nulls and no duplicate (pipeline, date) pairs in that window. The 2026-11-20 period is complete: the run ended at 03:12 and no later run exists. One caveat: file sizes come from the audit message text, which is free text and was parsed by pattern.

## What could not be verified

- Whether the source system produced data on 2026-11-20. Unblocked by read access to the source count table, or by a confirmation from the source team.
- Whether the header-only file was a one-off. Unblocked by the landing-zone listing for the last 30 days, which this account cannot read.

## Recommendations

| Order | Action | Owner type | Effort |
|---|---|---|---|
| 1 | Ask the source team to resend the 2026-11-20 file, then re-run the load | Source team, then data engineering | Small |
| 2 | Fail the job when the extract reads 0 rows on a business day | Data engineering | Small |
| 3 | Add a file-size check (under 1 KB is rejected) before the extract | Data engineering | Medium |

The first action restores the 41,000 stale records; the second and third stop a silent zero from reaching the three downstream products again.
