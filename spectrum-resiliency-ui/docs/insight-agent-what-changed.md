# Insight Agent: what changed for you

**Answers**
- You get an answer in the chat. A document (PDF, Excel) is built only when you ask for one; every answer offers Export.
- Each finding carries a chip: **Verified** (measured by a query you can open), **Inferred**, or **Open** (not measured). Click a chip to filter.
- "How was this determined?" lists every query with its row count, run time and snapshot date, and the database link if one was used.
- A Deep run that ran no new queries says so and offers to re-verify.
- Pick **Summary** (answer first) or **Detailed**. Detailed is the long form: an executive summary with the headline numbers, the scope (how the request was read, tables, filters, dates, environment), one section for each thing you asked (what the data shows, how it was measured, why it matters, what could explain it with each explanation marked verified, inferred or open, and what was ruled out), method and data-quality notes, what could not be verified, and recommendations by impact. It takes longer and uses more of your allowance or credits. If a Detailed answer comes back thin, a line under it says what is missing; ask to expand those parts. The same applies on Claude and on Kiro.

**Lineage**
- Attach the mapping workbook and ask where a column comes from. You get a table with the workbook, sheet and row, and the SQL cell it came from. No document is built.

**Reports**
- A rebuilt report opens with "What changed". The Reports library keeps every version.
- A report that would ship a broken diagram, an empty chart or raw code does not build; you get the reason.

**Your space**
- Left: chats, Reports library, Saved queries, Customize. Right: scope, run log, meters, connectors, open items.
- Type `/` for intents and `@` to mention a source. Messages sent while a run is going are queued.
- **Database links** (next to the connection): add your own links; the agent tries them in order when a table is not in the schema and tells you which one it used.

**Cost**
- You are told at 80% and 100% of your monthly cap. At 100% new runs pause until an administrator allows more; a run in progress finishes. Before a run, you see an estimate if it would cross the cap.

**Session**
- The timer appears only in the last 15 minutes, with a Renew button.
