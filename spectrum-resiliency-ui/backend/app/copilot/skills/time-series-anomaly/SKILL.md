---
name: time-series-anomaly
description: Read a trend: same-weekday baseline, a band not a previous day, level shift versus spike versus drift versus gap.
surfaces: agent, standalone
version: 1
---

# Time Series Anomaly

## When to use
- Trend, over time, baseline, week over week, seasonal, history, anomaly.

## Steps
1. Pick the baseline: same weekday, or month-end for month-end. Exclude days that are expected to be empty.
2. Judge each day against its band (median and a robust spread), and say how far outside it is.
3. Classify the pattern: level shift (new normal from a date), spike (one day), drift (slow slope), gap (missing days).
4. Check partial periods and late arrivals before calling a drop real.
5. Chart the series with the band and mark the flagged days; the caption says where to look.

## Output contract
- The pattern name, the first affected date, the size outside the band, and the chart.

## Pitfalls
- Comparing Monday with Sunday.
- Treating a holiday as an outage.
- A chart without the band.

Rules that always apply: read-only SELECT statements only; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
