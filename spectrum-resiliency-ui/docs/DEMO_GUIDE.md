# Five-minute leadership demo

Start: `bin/so demo` → open `http://127.0.0.1:8100/`. Reset the story any time: `bin/so stop && rm -rf data && bin/so demo`.
Everything you will see is **synthetic DEMO data** (amber "DEMO data" chips). The demo clock is fixed at 10:45 New York time on today's date and then runs in real time, so the scenario looks the same whenever you open it.

| Minute | Do | Say |
|---|---|---|
| 0:00 | Sign-in page → persona **Eden** (editor / on-call) → Sign in → open the **Pipeline Health** card | "One sign-in for monitoring, configuration and analysis. The session is an HttpOnly cookie; the token never touches the browser's storage." |
| 0:20 | **Horizon** | "Each product is judged against its contract: calendar, time zone, window, deadline and grace. Look at the flight board: grey is the agreed window, hatched is grace, the bar is the actual run, cyan is now." Point at the status words: *Zero volume*, *Late* + **missing**, *Failed*, *In progress* (Billing, still inside its window), *Not started* (Mobile — its Pacific window hasn't opened, so that is **not** a failure), *Suppressed* (planned maintenance), *No data* (month-end-only product). |
| 0:50 | Files and exports panel | "Labor extract: 7 of 8 parts, no done file, rows counted without headers against the source. The partner feed arrived on time — but every file is header-only." |
| 1:10 | Status → incident list → **Contact Dictionary: zero rows loaded** | "SEV1, Tier 1, not acknowledged, and it impacts the outbound partner feed." |
| 1:20 | Evidence | "Completed on time with 0 rows against a band of ~58–72k for a Wednesday. Sundays are expected to be empty — they show as gaps, not alerts. The upstream file arrived: 118 bytes, zero data rows after the header." |
| 1:40 | **Acknowledge**, **Start investigating**, **Ask why** | "One assistant, everywhere, with this incident as context." Let the plan and tool steps stream. |
| 2:10 | Analyst answer | "It names the cause with confidence and the rule that fired: a header-only source file. Every fact cites the query that produced it. *How was this determined?* shows the method, the provenance, assumptions — and what it could **not** establish." |
| 2:40 | Type *show source SQL*, then *compare with last week* | "Follow-ups use the conversation's context. The model — or anyone — can propose SQL; only the server's guard decides what runs, read-only." |
| 3:00 | Close Analyst → scroll the incident | "The incident page is a record, not a control panel: evidence, downstream impact, runbook and timeline. Recovery happens in the run tooling, outside this app; the next evaluation reflects it here." |
| 3:30 | Sign out → **Avery** (admin) | "Administrators get a sixth card, the Control Room: audit trail, users and roles, connections, system health." |
| 4:00 | Insight Agent → **Executive reports** → PDF | "Generated from the live evaluation, with the queries behind the figures." |
| 4:30 | Quick tour | Configurator → EH configurations, Data Quality → DQ trending, Control Room → System health, the light/dark switch. |

Other prompts worth trying in Analyst: *Give me today's health summary* · *Why is Work Order Fact late?* (ORA-01652 in upstream staging) · *Explain the DQ rejection spike on Customer Accounts* (one error code, one source system, sample rows) · *Why is the Labor Extract to S3 delivery incomplete?* · *Explain anomalies in labor snapshot over the last 60 days* · *same for PROD* (RBAC: Eden has no PROD role) · paste a `SELECT … FROM ETL_AUDIT.LOAD_RUN_AUDIT` · paste a `DELETE` to see the guard refuse it.

Automated replay of this whole demo with screenshots and assertions: `cd frontend && PW_CHROMIUM=/opt/pw-browsers/chromium OUT=../docs/screenshots node e2e-so/journey.mjs` (drop `PW_CHROMIUM` where Playwright's own browser is installed).

## v1.3: the new front door (3 minutes)

1. **Sign in** at `/login`.
   * Open "Your guide" and pick one of the 20 guides.
   * Type `editor@cox.com` with a wrong password: the guide covers its eyes, then gives a thumbs-down with the server's "Invalid email or password".
   * Use the Eden demo persona (or `Spectrum!Demo2026`): thumbs-up, then the hand-over to the cards.
2. **Workspace cards.** Hover a card to flip it; the backs show real counts (for example "1 error spike today"). An editor sees five cards; sign in as `admin@cox.com` to show the sixth, Control Room.
3. **Open Pipeline Health.** The card expands into the area.
   * The rail lists only Status, File transfers, Data products, Incidents and My workspace.
   * Open an incident: it shows the evidence, impact, runbook and timeline. Nothing is approved, recovered or run from the app.
   * Scroll Horizon, open File transfers, then Incidents.
4. **All workspaces → Data Reliability.** Open S2TM testing, then Test and validate. Switch light/dark from the header; the header stays navy glass.
5. **Sound.** Point out the speaker switch: it is on by default and the choice is remembered.


## v1.4: Jira and database switch in the Insight Agent (2 minutes)

1. Open **Analysis Agent → Insight Agent**. Point out the database picker and the green Read-only badge above the conversation.
2. **Connect Jira**: paste any token of 8+ characters (DEMO uses a synthetic Jira). Only "…last4" is shown back; the token cannot be read again. Real use: an administrator sets `SO_JIRA_URL` (and `SO_JIRA_AUTH`), each user pastes their own token.
3. Ask *Which Jira tickets are open?* (cited `J-…` reads), then *Summarise DATA-412* (status, latest comment, history, compared with today's product status).
4. Switch the database to **CHARTER_HR_DODS** and paste `SELECT * FROM CHARTER.ACCOUNT`: refused, because that connection only exposes `CHARTER_HR`. Paste a `DELETE`: refused on any connection.
5. Disconnect Jira: the token is deleted from the server.
6. Point out the Claude meter and each answer's badge ("Evidence engine · $0.00"). In DEMO, Claude is never called. In live use, "Go deeper with Claude" appears while budget remains; see `docs/CLAUDE_COST_CONTROL.md`.

## v1.2 additions to show (2 minutes)

* **Sign-in:** let the opening sequence play (about 3 s), then move the mouse: near particles and planes shift more than the core and the far dust.
* **Header → speaker icon:** turn sound on. Hover and click buttons, open a page, then sign out and back in to hear the transition sweep. Sound stays off until someone turns it on.
* **Monitor → Exception flow:** the red X marks where flow stops downstream of a failing product. Click Contact Dictionary to open its investigation (runs, header-only upstream file, incident, "Ask why").
* **Monitor → File exports:** 7 of 8 parts and a missing done file. Only that transfer animates, because it is the only one still in flight.
* **Monitor → Volume trending:** tick "Compare", type a threshold, select an anomaly from the list to drill in.
* **Account menu → Turn 3D effects off:** the app stays fully functional. Turn it back on to restore the world.
