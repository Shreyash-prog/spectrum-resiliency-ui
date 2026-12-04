# S2TM testing screen: what changed for you

**One page. Applies to the S2TM review in Data Reliability.**

## The flow
Four steps, one at a time: **Upload and connect**, **Review findings**, **Review SQL and approve**, **Run and report**.
When you finish a step it folds into a line ("12 statements · all valid · approved by dana") with a **Change** link. The **Continue** button at the bottom says why it is off when it is.
Your work is saved as you go. Open the same document again and you are offered **Resume**.

## Step 1: Upload and connect
- The headline tells you the coverage: **"3 of 23 tables reachable. 20 need a schema or database link."**
- **Tables in this workbook** lists every table with its role, rows and mapped columns.
- Problems are named with a fix next to them: a blank or `NA` schema, two table names run together, a table with no mapped columns.
- **Access via:** set how a schema is reached once (for example `PEDW_READ_ONLY.WORLD`) and override single tables. Spectrum tries your connection first, then the database links it can see, and proposes the one that works. Your choices are remembered per connection and schema.
- **Write the reconciliation SQL** stays off until every table you have not skipped is reachable. The reason is shown beside the button.

## Step 2: Review findings
- **"9 of 16 resolved"** is always visible. Chips filter by severity, open or resolved, and unverified. Group by table or type.
- Pick a finding to see **What**, **Why it matters** and an editable **Fix**. Then **Apply fix** or **Dismiss** (a reason is required). Select several for bulk actions.
- Claude's findings that cite rows or names that do not exist stay marked **Unverified**.
- **Missing logic:** choose what Claude should do and how the logic is written, then **Draft with Claude**, or **Write it myself**.
- **Improvements to the workbook:** fixes you applied plus Claude's suggestions. **Generate corrected workbook** gives you a new file; the original is never changed.

## Step 3: Review SQL and approve
- **Date filters:** **Find date columns** shows, per table, columns of type date, numbers like `20261031` or `202610`, and text dates, with the range of values found. Partition and indexed columns come first. Pick columns, choose a condition, and the exact `WHERE` fragment appears as you type.
- Define the **reporting period once** (dates, a whole month, or a preset) and let each table map it: a date in the period, the month's last day, the first day, or a yyyymm number.
- A table with tens of millions of rows and no date filter gets a warning.
- **Keys** come from the workbook, else the database's primary key, else you choose ("No keys set, choose").
- After the SQL is written, every table and every date filter in it is checked against what you set. A mismatch is marked **Unverified** and blocks approval until fixed or unticked.
- **Approve as <your name>:** the approval is logged with your name. You approve and run your own review.

## Step 4: Run and report
- The run is a job: progress per table, a live clock, "last update Ns ago" (amber after 20 seconds, red after 120), **Cancel** (stops the database statement), and results that appear as they finish.
- **Save to Reports** puts the report in Quality, Reports. **Ask the Analyst about this result** copies a ready question and opens the Analyst.

## Not in this release
- The Analyst does not pre-fill the question yet; it is copied to your clipboard.
- Cancel stops the statement in flight on Oracle. In demo mode runs are instant, so cancel only stops before the next statement.
- Source-side date filters reuse the target's column names; if the source names a column differently, use the advanced condition field.
