Here is the analysis.

```json
{
  "summary": "LABOR_SNAPSHOT_INT is mostly complete; the business key may not be unique and EMP_KEY has nulls.",
  "tests": [
    {"id": "T1", "category": "uniqueness", "title": "Business key is unique per snapshot", "rationale": "PK is SNAPSHOT_DT, EMP_KEY, SITE_KEY, EFF_START_DT per the profile.", "sql": "SELECT SNAPSHOT_DT, EMP_KEY, SITE_KEY, EFF_START_DT, COUNT(*) AS ROW_CNT FROM CHARTER.LABOR_SNAPSHOT_INT GROUP BY SNAPSHOT_DT, EMP_KEY, SITE_KEY, EFF_START_DT HAVING COUNT(*) > 1 FETCH FIRST 200 ROWS ONLY", "expected": "0 rows", "severity": "critical", "columns": ["SNAPSHOT_DT", "EMP_KEY", "SITE_KEY", "EFF_START_DT"], "verifies": ["D1"]},
    {"id": "T2", "category": "completeness", "title": "Snapshot date is always present", "rationale": "SNAPSHOT_DT is the partition key.", "sql": "SELECT * FROM CHARTER.LABOR_SNAPSHOT_INT WHERE SNAPSHOT_DT IS NULL FETCH FIRST 200 ROWS ONLY", "expected": "0 rows", "severity": "high", "columns": ["SNAPSHOT_DT"]},
    {"id": "T3", "category": "completeness", "title": "Employee key is populated", "rationale": "Profile shows EMP_KEY null % above zero.", "sql": "SELECT COUNT(*) AS FAIL_COUNT FROM CHARTER.LABOR_SNAPSHOT_INT WHERE EMP_KEY IS NULL", "expected": "= 0", "severity": "high", "columns": ["EMP_KEY"], "verifies": ["D2"]},
    {"id": "T4", "category": "validity", "title": "Effective start is not in the future", "rationale": "Future effective dates break point-in-time joins.", "sql": "SELECT * FROM CHARTER.LABOR_SNAPSHOT_INT WHERE EFF_START_DT > SYSDATE FETCH FIRST 200 ROWS ONLY", "expected": "0 rows", "severity": "medium", "columns": ["EFF_START_DT"]},
    {"id": "T5", "category": "timeliness", "title": "Latest snapshot is recent", "rationale": "Daily load.", "sql": "SELECT COUNT(*) AS FAIL_COUNT FROM (SELECT MAX(SNAPSHOT_DT) AS M FROM CHARTER.LABOR_SNAPSHOT_INT) WHERE M < TRUNC(SYSDATE) - 2", "expected": "= 0", "severity": "low", "columns": ["SNAPSHOT_DT"]}
  ],
  "discrepancies": [
    {"id": "D1", "type": "key_mismatch", "source": "CHARTER.LABOR_SNAPSHOT_INT", "target": "CHARTER.LABOR_SNAPSHOT", "evidence": "Distinct count of the key columns is below the row count in the profile.", "impact": "Duplicate rows double count labour hours.", "recommendation": "Deduplicate on the business key before load.", "severity": "critical"},
    {"id": "D2", "type": "null_handling", "source": "EMP_KEY", "target": "EMP_KEY", "evidence": "EMP_KEY null % is 0.4 in the profile.", "impact": "Rows drop out of employee joins.", "recommendation": "Default to -1 or reject in DQ.", "severity": "medium"}
  ],
  "assumptions": ["insufficient evidence: no S2T mapping supplied, so transformation logic was not checked"],
  "coverage": {"columns_tested": 4, "columns_total": 10}
}
```
