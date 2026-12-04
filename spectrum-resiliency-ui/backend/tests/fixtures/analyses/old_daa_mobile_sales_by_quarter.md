# Spectrum Mobile Sales Performance – 2026-Q2 vs 2026-Q3

PROD / EDW · 02 Nov 2026 14:35

## 1 Executive summary

Mobile (PRODUCT_TYPE = 'Wireless') completed lines rose 46.0% from 22,506 in 2026-Q2 (May 2026) to 32,855 in 2026-Q3 (1–24 Sep 2026). Normalised for the shorter September window, the daily rate rose from about 726 to 1,369 lines per day (+88.6%). Mobile PSUs rose 55.7% (18,844 → 29,334) and the cancel rate held at 1.3%.

Growth came almost entirely from existing customers adding Mobile Unlimited (8,524 → 23,901 lines, +180%), while Pay As You Gig collapsed (6,640 → 499 lines, −92.5%). New-customer mobile sales were nearly flat (+3.8%).

Important limitation: this database holds only one month per quarter (May for Q2, 1–24 Sep for Q3), so "quarter-over-quarter" compares these two windows, not full quarters.

## 2 Quarterly mobile performance

| Measure (completed orders) | 2026-Q2 (May) | 2026-Q3 (1–24 Sep) | Change |
|---|---|---|---|
| Mobile lines sold | 22,506 | 32,855 | +46.0% |
| Mobile lines per day | 726 | 1,369 | +88.6% |
| Mobile PSUs | 18,844 | 29,334 | +55.7% |
| Distinct mobile customers | 19,378 | 31,651 | +63.3% |
| Existing customers who added mobile (migration proxy) | 12,480 | 24,174 | +93.7% |
| New customers who took mobile | 7,147 | 7,806 | +9.2% |
| Mobile customers on an order with a Spectrum-priced product | 0 | 2,092 | new in Q3 |
| Cancel rate (order lines) | 1.3% | 1.3% | flat |

### 2.1 Customers who migrated to mobile

No mobile product is labelled "Spectrum" in the data (all Wireless rows carry PRODUCT_PRICING_PLAN = 'LEGACY'). Two proxies are therefore reported:

- Existing customers adding mobile (SALES_TYPE = 'Upgrade'): 12,480 → 24,174, nearly doubling.
- Mobile customers whose same work order moved another product to Spectrum pricing: 2,092 in Q3. Spectrum pricing does not exist in the May data, so there is no Q2 comparison.

## 3 Key trends

Figure 1. Mobile lines sold +46% QoQ (22,506 → 32,855): growth comes from existing customers on Unlimited

- Existing customers on Mobile Unlimited: 8,524 → 23,901 lines (+180%).
- Pay As You Gig: 6,640 → 499 lines (−92.5%); Unlimited is now about 98% of lines.
- New-customer (Acquisition) mobile lines: 8,398 → 8,714 (+3.8%).

| Segment | 2026-Q2 | 2026-Q3 |
|---|---|---|
| Existing customer – Unlimited | 8,524 | 23,901 |
| Existing customer – Pay As You Gig | 5,578 | 238 |
| New customer – Unlimited | 7,335 | 8,452 |
| New customer – Pay As You Gig | 1,062 | 261 |
| Unknown tier | 7 | 3 |
| **Total** | **22,506** | **32,855** |

## 4 Comparison across products

Figure 2. Mobile and Video doubled their daily sales rate; Internet (Data) grew only 33%

| Product | Q2 PSU | Q3 PSU | Q2 PSU/day | Q3 PSU/day | Per-day change | Q3 cancel rate |
|---|---|---|---|---|---|---|
| Data (Internet) | 102,302 | 105,439 | 3,300.1 | 4,393.3 | +33.1% | 7.4% |
| Wireless (Mobile) | 18,844 | 29,334 | 607.9 | 1,222.3 | +101.1% | 1.3% |
| Video/Cable | 10,394 | 17,023 | 335.3 | 709.3 | +111.5% | 9.3% |
| Telephone | 2,927 | 3,528 | 94.4 | 147.0 | +55.7% | 11.1% |

Mobile has by far the lowest cancel rate of any product.

## 5 Comparison across sales channels

Figure 3. Online mobile sales grew 5x (936 → 4,908 lines); Cox Owned Retail share fell from 42.5% to 36.3%

| Channel group | Q2 lines | Q3 lines | Change | QoQ % | Q2 share | Q3 share |
|---|---|---|---|---|---|---|
| Cox Owned Retail | 9,569 | 11,910 | +2,341 | +24.5% | 42.5% | 36.3% |
| Inbound | 4,540 | 6,938 | +2,398 | +52.8% | 20.2% | 21.1% |
| Online | 936 | 4,908 | +3,972 | +424.4% | 4.2% | 14.9% |
| Customer Loyalty / Retention | 2,425 | 4,542 | +2,117 | +87.3% | 10.8% | 13.8% |
| Third Party Retail | 3,489 | 3,549 | +60 | +1.7% | 15.5% | 10.8% |
| Outbound | 162 | 369 | +207 | +127.8% | 0.7% | 1.1% |
| Sales Operations | 366 | 335 | −31 | −8.5% | 1.6% | 1.0% |
| Cox Business | 247 | 1 | −246 | −99.6% | 1.1% | 0.0% |
| Unmapped (agent not in LABOR) | 483 | 130 | −353 | −73.1% | 2.1% | 0.4% |

The Cox Business drop to almost zero looks like re-routing of those sales rather than a real collapse.

## 6 Comparison across agents

| Measure | 2026-Q2 | 2026-Q3 |
|---|---|---|
| Agents with ≥1 completed mobile line | 1,776 | 2,455 |
| Average lines per agent | 12.4 | 13.3 |
| Median lines per agent | 9 | 8 |
| Top-10 agents' share of lines | 4.4% | 14.9% |
| Top-decile agents' share of lines | 32.4% | 40.9% |

Concentration rose mostly because of one ID, agent 250001 (Cox.com): 319 → 4,069 lines, about 83% of Online's Q3 lines. It is almost certainly the website's sales ID, not a person.

Best individual sellers (Q3): 241244 Digital Store (72 → 128), 236361 Digital Store (58 → 115), 248793 3rd Party Exclusive Dealer (41 → 106), 234274 3rd Party Exclusive Dealer (88 → 93).

High turnover: 1,357 agents in both periods, 1,720 only in Q3, 600 only in Q2.

## 7 Method and data sources

- Q3 (1–24 Sep 2026): CHARTER.SALES_PERFORMANCE (364,763 rows; primary key unique).
- Q2 (May 2026): CHARTER.SALES_PERFORMANCE_INT_HIST_24 (256,495 rows; key unique).
- Channel: selling agent (SALES_EMP_KEY) joined to CHARTER.LABOR, latest record per EMP_KEY; matched for 99.4% of mobile rows.
- Sales definition: WORK_ORDER_STATUS = 'Completed'; mobile sales = SUM(MOBILE_LINE_CNT); quarter by TIME_KEY.

```sql
SELECT TO_CHAR(TIME_KEY,'YYYY')||'-Q'||TO_CHAR(TIME_KEY,'Q') AS qtr,
       SALES_TYPE, PRODUCT_TIER,
       SUM(NVL(MOBILE_LINE_CNT,0)) AS mobile_lines,
       COUNT(DISTINCT CUSTOMER_KEY) AS customers
  FROM CHARTER.SALES_PERFORMANCE
 WHERE TIME_KEY >= DATE '2026-09-01' AND TIME_KEY < DATE '2026-10-01'
   AND PRODUCT_TYPE = 'Wireless' AND WORK_ORDER_STATUS = 'Completed'
 GROUP BY TO_CHAR(TIME_KEY,'YYYY')||'-Q'||TO_CHAR(TIME_KEY,'Q'), SALES_TYPE, PRODUCT_TIER;
-- same query on CHARTER.SALES_PERFORMANCE_INT_HIST_24 for May 2026
```

## 8 Assumptions and limitations

- "Spectrum Mobile" = PRODUCT_TYPE 'Wireless'; all its rows are priced LEGACY, so migration is a proxy.
- Only two partial quarters exist; loading the missing months would allow a true quarterly trend.
- Pending orders in the 14 Oct snapshot (Future Billed, Missing, Not Done) are excluded.
- Channel reflects the agent's current LABOR record, not necessarily the one at the time of sale.
- Mobile revenue (PRODUCT_MRR_TOTAL_AMT) is barely populated ($11.6K May, $8.2K Sep) and is not reported.
