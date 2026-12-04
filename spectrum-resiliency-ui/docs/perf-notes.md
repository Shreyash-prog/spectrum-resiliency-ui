# Fast first rows: Configurator and Pipeline Health

Request: the first 10 rows must appear very fast so a page never looks stuck.

## What was slow (found by measuring and by reading the live code paths)

| Where | Cause | Effect |
|---|---|---|
| Configurator list (`GET /studio/configs`) | Returned **every** config (up to 5,000) and linted each one (about 4 ms per row) before sending anything; the page waited for all of it | Demo: 38 EH configs 190 ms server time, 126 S3 configs 210 ms; at 5,000 configs about 20 s. First row waited for all rows |
| Same query on Oracle | The config JSON is a CLOB. Fetched as a LOB it is read **one row at a time (one network round trip each)**; the metadata databases were asked one after another | Seconds per thousand configs |
| Pipeline Health (`/so/command-center`, `/so/pipeline`, `/so/products`) | Judging the whole catalog is one heavy build. It was cached in memory only, so after a restart or 15 idle minutes the first person waited for every query. `eh_real.configs` had the same per-row CLOB reads. Oracle rows came back 100 per round trip | Cold first load = the full build |
| Pipeline overview | Not in the instant-repaint cache that the Status page already had | Skeleton on every visit |

## What changed

1. **Paged first request.** `GET /studio/configs?limit=10` (max 200, `offset` supported) returns just the newest 10 in one small query (about 35-65 ms in demo, independent of how many configs exist). The UI asks for that page first, then the full list in the background for instant filters and select-all. A line under the toolbar says "Showing the 10 newest of N" until the rest is in.
2. **Short-lived copy and lint memo.** The list is kept 20 s and dropped by any config write (insert, update, delete). Lint counts are kept per row version for 10 minutes, so the full list stops costing a lint per row on repeat.
3. **Oracle round trips.** Config JSON now arrives as text with its row (`outputtypehandler`), rows come in batches of 1,000 (`arraysize`/`prefetchrows`), and the metadata databases are asked at the same time (each keeps the caller's environment). Same read-only statements, same row limits and timeouts.
4. **Status pages open on the last copy.** Each built page (Status, Pipeline Health, products) is also saved to `status_snapshots/` in the state folder (status data only, no secrets, size capped at 4 MB, replaced atomically). When the page is cold in this process the snapshot is returned at once and ONE background refresh rebuilds it. `fresh=1` (the Refresh button) still bypasses everything and rebuilds now.
5. **Instant repaint in the browser.** The first page of the config list and the Pipeline overview join the Status page in the per-tab, per-person `sessionStorage` copy (30 min, 600 KB cap): rows are drawn before any request returns, then replaced.
6. **Server-Timing.** `/studio/configs`, `/so/command-center`, `/so/pipeline` and `/so/products` send a `Server-Timing` header: `db`, `summarise` (config list), `page`, `total`, and `source` (`built`, `cache`, `hit`, `stale`, `snapshot`, `forced`). Durations and a source word only.

## Measured (demo backend, same machine, Playwright, in-app route change to first row on screen)

| Page | Before first visit | After first visit | Before 2nd | After 2nd |
|---|---|---|---|---|
| Configurator EH | 1,071-1,203 ms | 239 ms | 405-681 ms | 159 ms |
| Configurator S3 | 480-546 ms | 182 ms | 436-495 ms | 163 ms |
| File transfers | 129-146 ms | 263 ms* | 81-106 ms | 98 ms |
| Status (Pipeline Health) | 199-215 ms | 347 ms* | 122-149 ms | 135 ms |

\* demo only: the after numbers ran through a proxy to a second backend, and the demo evidence is computed on every request (cache off in demo). Live mode serves these pages from the cache or the snapshot. They are not a regression; they are inside run-to-run noise.

API level, `limit=10` versus full: 65 ms vs 188 ms (EH, 38 rows), 26 ms vs 208 ms (S3, 126 rows). The gap widens with the number of configs: the page is constant, the full list grows.

## Not verifiable in demo mode

The Oracle paths (CLOB as text, 1,000-row batches, parallel metadata databases, the live evidence build). They are standard python-oracledb settings but were only exercised by import and by the demo store, which ignores them.

## What to send back from the server

Open the page, DevTools, Network, click the request, Timing tab (or Response Headers) and send the `Server-Timing` value for:
`/api/v1/studio/configs?framework=eh&limit=10`, `/api/v1/studio/configs?framework=eh`, `/api/v1/so/command-center`, `/api/v1/so/pipeline?period=24h`.
Also the line count of `bin/so logs | tail -40` if a page is still slow.

## Budgets (scratchpad script `perf-budget.mjs`)

First rows after an in-app route change: first visit under 1,200 ms, second visit under 400 ms (demo, warm backend).
