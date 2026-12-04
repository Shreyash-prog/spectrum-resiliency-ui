# Surcharge lineage into Business Sub Account Activity and the Aug/Sep correction

What I delivered: a checked lineage for the surcharge into Business Sub Account Activity (BSA), with one diagram and two new measurements (Q68, Q69). I did not build the xlsx, and the 40 asks are not answered one by one.

The pasted text describes a workbook, but only a screenshot is attached. The screenshot is a four-box flow: rate/tax lookup, CPF fact, correction rows, BSA target. I could not open the workbook, so I could not check its rules, merge SQL or table names. Everything below that comes from the workbook is "as described", not verified.

## What the database confirms

- Visible objects: EDW.CUSTOMER_PRODUCT_FACT (CPF), EDW.COMM_PROD_CODE_MON_FACT, EDW.RATE_MASTER_DIM, EDW.TAR_CODE_DIM, EDW.TAX_GRP_DTL_FACT, EDW.TAX_RATES_DIM and CHARTER.BUSINESS_SUB_ACCOUNT_ACTIVITY. I only checked that they exist and are queryable, not their contents.
- Not visible to this account: CHARTER.BUSINESS_MISSING_SURCHARGE, CHARTER_SB.BUSINESS_SUB_ACCOUNT_ACTIVITY_STG, CHARTER.BUSINESS_SUB_ACC_TEST and the PEDW_READ_ONLY.WORLD link. So I could not check the correction table's DDL, the staging table, or what the merge writes to.

Inferred: No standalone surcharge column in BSA. The BSA columns have no surcharge field. The only candidate is PRODUCT_MONTHLY_RECURRING_CHARGE (NUMBER(12,2)). That fits the description that the correction is added to it.

Inferred: Source named in the BSA table comment. It lists PEDW.EDW.COMM_PROD_MON_FACT and PEDW.EDW.COMM_PROD_DAILY_FACT as immediate sources. The workbook text says COMM_PROD_CODE_MON_FACT. That name may be a typo, a different table or a view, so confirm which one feeds SERVICE_RT.

Inferred: OUTLET_TYPE_KEY is not a BSA column. The BSA primary key is SNAPSHOT_DT, ACTIVITY_AS_OF_DT, CUSTOMER_KEY, PRODUCT_CD and BILL_WITH_CUSTOMER_KEY. So leaving it out of the merge match is consistent with the target grain. The risk is that one customer and product can have several outlet types in CPF.

Open: Test target. The workbook SQL says MERGE INTO business_sub_acc_test, and that table is not visible here. The documented target is CHARTER.BUSINESS_SUB_ACCOUNT_ACTIVITY. Confirm the real target before anyone runs the merge.

## Correction population in CPF (Q68)

I applied the stated rule to product 15592 and outlet 5. A customer qualifies when it has $32 in July and October and $0 in the month being corrected. The count of customers with a surcharge row in CPF is 62,397.

| Measure | Customers |
|---|---|
| $32 in July | 48,784 |
| $32 in October | 43,486 |
| $32 in both July and October | 42,911 |
| Qualifying for August | 13,977 |
| Qualifying for September | 21,061 |
| $32 in July, $0 in September, not $32 in October | 4,309 |

Missing rows: I counted only customers that have a CPF row for the month. A customer with no row at all is not counted. Not tested: I did not check the "no $32 already recorded" clause in BUSINESS_MISSING_SURCHARGE, because that table is not visible. {verified, Q68}

## Impact on the customer from the first investigation

Inferred: Customer 3508509 had $32 in July, $0 in September and $0 in October. It fails the "$32 in October" condition, so the stated rule would not correct it.

Open: Its outlet type is 4 in 18 of its 19 product-15592 rows for 2026-09-30 and 5 in one (Q69). I did not check which row is service 27101. If the 27101 row is outlet 4, the outlet-5 filter excludes it as well.

## Lineage

The surcharge flows from the rate and tax lookups into CPF SURCHARGE_AMT. That feeds the correction table, which is added to PRODUCT_MONTHLY_RECURRING_CHARGE. The regular charge reaches BSA from SERVICE_RT through staging.

```mermaid
flowchart LR
A[RATE_MASTER_DIM] --> B[EDW.CUSTOMER_PRODUCT_FACT SURCHARGE_AMT]
T[TAX_RATES_DIM class S] --> B
B --> C[CHARTER.BUSINESS_MISSING_SURCHARGE NOT visible]
C -->|merge on month-end, CUSTOMER_KEY, PRODUCT_KEY, NON_RECURRING_CHARGE=0| E[CHARTER.BUSINESS_SUB_ACCOUNT_ACTIVITY]
S[EDW.COMM_PROD_CODE_MON_FACT SERVICE_RT] --> G[CHARTER_SB.BUSINESS_SUB_ACCOUNT_ACTIVITY_STG NOT visible]
G --> E
```

## Remediation checks before running the merge

1. Confirm the production target table and schema.
2. Confirm the October $32 rule. It excludes customers like 3508509 whose October surcharge is also missing.
3. Decide whether outlet type should be in the merge match, because BSA has no outlet column.
4. Confirm the source table name (COMM_PROD_CODE_MON_FACT or COMM_PROD_MON_FACT).
5. Get the DDL for BUSINESS_MISSING_SURCHARGE.

## Not delivered

- Files and builds: the xlsx, the SQL and Informatica package, and the interactive artifact. They need the workbook and the missing objects.
- Per-ask coverage: most of the 40 asks restate the pasted text, so one combined answer covers them.

## Implementation SQL (a proposal written from the description, not run)

```sql
MERGE INTO CHARTER.BUSINESS_SUB_ACCOUNT_ACTIVITY t
USING (SELECT TIME_KEY, CUSTOMER_KEY, PRODUCT_KEY, SUM(SURCHARGE_AMT) AMT
       FROM CHARTER.BUSINESS_MISSING_SURCHARGE GROUP BY TIME_KEY, CUSTOMER_KEY, PRODUCT_KEY) s
ON (t.ACTIVITY_AS_OF_DT=s.TIME_KEY AND t.CUSTOMER_KEY=s.CUSTOMER_KEY AND t.PRODUCT_KEY=s.PRODUCT_KEY AND t.NON_RECURRING_CHARGE=0)
WHEN MATCHED THEN UPDATE SET t.PRODUCT_MONTHLY_RECURRING_CHARGE = t.PRODUCT_MONTHLY_RECURRING_CHARGE + s.AMT;
```

Re-run safety: the merge adds to the charge each time it runs. Make it idempotent, or run it once.

## Assumptions

- I used month-end snapshots in TIME_KEY.
- I treated the pasted text as the workbook's description.
- No table was altered, and I ran only read-only queries.
