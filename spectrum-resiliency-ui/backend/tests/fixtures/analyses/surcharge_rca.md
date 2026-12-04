# Surcharge root cause analysis: customer 3508509, product 15592

Delivered: a chat analysis with one chart. The exact ETL step is not identified. I found no ETL mapping documents and could not see the ETL code. Everything below comes from five queries (Q63-Q67).

## Does the surcharge exist in ICOMS, and is it in the fact?

ICOMS has no surcharge for this service. The source rows for site 132, account 1898902, occurrence 1 (Q64) have no surcharge column. The nearest fields are SPREAD_CHG, SPREAD_TOTAL_DOLLARS and CAMPAIGN_DOLLARS.

- Service 27101 (the one the fact carries for product 15592) shows SPREAD_CHG blank, spread dollars 0.00 and SERVICE_RATE 41.17. It is active, with journal date 2026-11-01.
- The only spread-charged services are 27804 (50.0 for quantity 15, 750.00 spread total), 27807, 27811 (15.00) and 27901. All four are status D (disconnected) as of 2026-10-21. {verified, Q64}
- The fact held a surcharge until August 2026. EDW.CUSTOMER_PRODUCT_FACT (Q65) shows SURCHARGE_AMT = 32 and AMOUNT_CHARGED = 73.17 against ORIG_AMOUNT_CHARGED = 41.17 from December 2025 to August 2026. The 2026-09-30, 2026-10-31 and 2026-11-30 snapshots show SURCHARGE_AMT = 0 and AMOUNT_CHARGED = ORIG_AMOUNT_CHARGED = 41.17. {verified, Q65}

Inferred: The source does not support a surcharge on 27101 today. The fact's ORIG_* columns (41.17) match the ICOMS SERVICE_RATE of 41.17, and the surcharge is the gap on top of that.

## Lineage

The chain I could prove is: ICOMS ALL_CUSTOMER_SERVICES (via the PSTAGE.WORLD link), then an intermediate table with the same layout as the fact, then EDW.CUSTOMER_PRODUCT_FACT.

- Intermediate table. CCAP.CPDFTEMP has the same 69 columns as the fact. For this customer it holds January 2024 rows with SURCHARGE_AMT 32.17 and ORIG_AMOUNT_CHARGED 32.17. Its last_analyzed date is 2024-02-01 and I did not check how current it is. {verified, Q67}
- Not visible here. I could not see the ETL code, the mapping, or where the surcharge amount is derived.
- Related table. CCAP.CUST_ACCT_PRODUCT_FLAGS_92026 has a MOBILE_SURCHARGE flag. It is related by name only.

## ETL step that dropped the surcharge

Not identified. What the data does show:

- Timing. The fact's surcharge turned off at the 2026-09-30 snapshot.
- Likely mechanism (Inferred). The surcharge comes from the now-disconnected spread services (27804, 27811 and similar), or from a rate lookup that stopped matching. This is not proven. It would need the mapping document or the ETL SQL.
- Load-date oddity. The Sep and Oct 2026 rows have LAST_UPDATE_DT 2026-09-29 and 2026-10-29, before month-end. Earlier months were stamped on the 1st of the next month. This suggests a changed load schedule or a rerun. {verified, Q65}

## When it first differed

Surcharge history for this combination (Q65):

| Period | SURCHARGE_AMT |
|---|---|
| Oct 2021 - Nov 2021 | 16 |
| Dec 2021 - Nov 2022 | 19 |
| Dec 2022 - Nov 2023 | 22 |
| Dec 2023 - Nov 2024 | 27 |
| Dec 2024 - Nov 2025 | 0 |
| Dec 2025 - Aug 2026 | 32 |
| Sep 2026 onward | 0 |

First discrepancy in the July 2026 window: the 2026-09-30 snapshot. The surcharge steps up each December and was zero for a full year starting December 2024, so a zero is not new for this customer.

## Isolated or broad?

It is not clearly broad, and I did not test it fully. For product 15592 across all customers (Q66), rows with a surcharge were 48,785 in July, 32,194 in August, 22,372 in September and 43,487 in October. The count dipped in September, then recovered. Open: I did not test which customers lost a surcharge from August to September.

## Impact

- Inferred. This customer: about 32 per month of AMOUNT_CHARGED is missing from September 2026 on, for 3 snapshots, about 96. Whether ICOMS still bills it is unconfirmed, since the source has no surcharge on 27101.
- All customers on product 15592. Surcharge dollars were 1.56M in July, 1.03M in August, 0.72M in September and 1.39M in October. {verified, Q66}
- Open. Downstream marts and reports were not traced.

## Remediation and prevention (provisional)

1. Confirm with billing whether the 32 should still apply to 27101. If so, find the lookup that stopped matching.
2. Add a monthly check that compares the SURCHARGE_AMT row count and sum against the prior month and alerts on a drop of more than 20%.
3. Review the September load schedule, because the load dates moved earlier.

## Assumptions

- Account 1898902 is masked in the output as ACCT#cd91.
- I used the TIME_KEY month-end snapshot as the time axis.
- "Surcharge" is the SURCHARGE_AMT column, which equals AMOUNT_CHARGED minus ORIG_AMOUNT_CHARGED.

## Open questions

- Can you attach the ETL mapping or the SQL that populates SURCHARGE_AMT?

## Queries

- Q64 source: SELECT SITE_ID, ACCOUNT_NUMBER, SERVICE_CODE, SERVICE_RATE, SPREAD_CHG FROM PSTAGE.ALL_CUSTOMER_SERVICES@PSTAGE.WORLD WHERE SITE_ID=132 AND ACCOUNT_NUMBER=1898902 AND SERVICE_OCCURRENCE=1
- Q65 target history: SELECT TIME_KEY, SERVICE_CD, AMOUNT_CHARGED, ORIG_AMOUNT_CHARGED, SURCHARGE_AMT, LAST_UPDATE_DT FROM EDW.CUSTOMER_PRODUCT_FACT WHERE CUSTOMER_KEY=3508509 AND PRODUCT_KEY=15592 AND CUST_SVC_OCCURRENCE_NBR=1 ORDER BY TIME_KEY
- Q66 breadth: SELECT TIME_KEY, COUNT(*) N, SUM(CASE WHEN SURCHARGE_AMT>0 THEN 1 ELSE 0 END) SURCH_ROWS, SUM(SURCHARGE_AMT) SURCH_SUM FROM EDW.CUSTOMER_PRODUCT_FACT WHERE PRODUCT_KEY=15592 GROUP BY TIME_KEY
- Q67 staging: SELECT * FROM CCAP.CPDFTEMP WHERE CUSTOMER_KEY=3508509 AND PRODUCT_KEY=15592 FETCH FIRST 5 ROWS ONLY
