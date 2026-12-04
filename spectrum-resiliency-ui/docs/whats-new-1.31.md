# What changed for you in 1.31.0

**Insight Agent**
- **Focus mode:** press the Focus mode button (or Ctrl/Cmd+Shift+F) to get the chat full screen. Escape brings you back to exactly where you were. Drawers on the left (chats, Reports, saved queries) and right (scope, run log, meters, connectors, open items) open when you need them.
- **Answer settings** (Fast/Deep/Auto, Summary/Detailed, Memory) live in the left sidebar. Follow-up suggestions are one compact row.
- **Detailed is now the long form** (1.31.25): executive summary, scope, a section per question with the numbers, how they were measured, why they matter, the explanations ranked and marked verified / inferred / open, what was ruled out, method and data-quality notes, what could not be verified, recommendations. A thin Detailed answer gets a line saying what is missing. Summary and Fast are unchanged. Works the same on Claude and Kiro (`docs/kiro-parity.md`).
- **Skills:** Claude loads in-house playbooks for root cause, reconciliation, lineage, requirement-to-ETL code, SQL conversion, Jira solutions, S2TM review, Verity, data modeling and four industry packs (telco, financial services, insurance, healthcare). New `/pipeline`, `/convert`, `/update`, `/solution`, `/model` and `/categorise` commands.
- **Database links:** type your own links per connection; the agent tries them when a table isn't in its schema.
- **Documents are kept for 2 days**, then deleted.

**Charts everywhere**
- Expand any chart to full screen, switch type, isolate a series, zoom, compare, view the data, pick a palette. Download as PNG or CSV, or as an HTML, PowerPoint, Excel, PDF or Word file. Downloads are built on request and not stored.

**S2TM:** a four-step circuit with a live clock; a table inventory with database-link access; a findings queue; SQL checked before approval; the person who ran the review approves.

**Sign-in and cards:** a night-sky video behind sign-in; the cards page has its own video per theme and a carousel.

**Not in this release:** native PowerDesigner or erwin files (you get DDL and Excel templates to import), ticket creation in Jira (Jira stays read-only), a real run against production Oracle (all checks used the demo and stand-ins).
