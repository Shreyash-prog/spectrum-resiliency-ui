# Kiro connection

Spectrum can run the Insight Agent (the Analyst) on **Kiro** (kiro.dev, AWS) instead of Claude. Each person signs in to their **own** Kiro account from the Kiro card, and every question they ask runs the Kiro CLI **as them**, so their own Kiro credits pay. This is the design running on the production server; it is implemented in `backend/app/copilot/kiro_cli.py` (the `kiro` provider in `providers.py`, the `/copilot/kiro/*` routes in `router.py`, the card in `analysisSources.tsx`, the usage view in `usage_details.py` / `usageDetails.tsx`).

An earlier, different design (a Kiro API key stored in the vault) was written from public documentation, never ran against a real Kiro, and has been **retired**. Only its model registry and Auto router were kept (see "Model picker" below).

## Turning it on

Each person chooses their own engine on the **AI engine** card of the Insight Agent (Claude | Kiro). `SO_INSIGHT_ENGINE` in `backend/.env` is the **default** for people who have not chosen: `kiro` makes Kiro the default, anything else (or nothing) makes Claude the default. `SO_INSIGHT_ENGINE_LOCK=1` pins that value for everyone: the switch is disabled and saved choices are ignored until the lock is lifted. Switching never removes the other engine's connection (a Claude token or a Kiro sign-in stays stored). The choice is kept per person in table `so_engine_prefs`; `kiro_cli.engine_for(email)` is what every request uses, `kiro_cli.insight_engine()` is the server default. Install `kiro-cli` once on the server, then:

```
bash deploy/kiro/setup_kiro.sh <SO_KIRO_ROOT>     # creates the root folder, mode 700; run as the service user
# set the SO_KIRO_* variables below in backend/.env, restart the service
```

`deploy/kiro/probe_kiro.sh` records `--help` output and a signed-out `whoami` from a throwaway home (it never logs in). `deploy/kiro/probe_stream.sh <person's home folder>` captures one real `stream-json` sample so the step display can be checked (it spends a few credits). Never run `kiro-cli login` as the shared service account: people sign in from the app.

## Sign-in (device flow)

1. The person presses **Connect Kiro**. Spectrum starts `kiro-cli login --license pro --identity-provider <SO_KIRO_START_URL> --region <SO_KIRO_REGION> --use-device-flow` in that person's own home folder.
2. A dialog ("Sign in to Kiro") shows the sign-in link as a button, the address, and the code with Copy. Only `https` links to the company start URL or AWS / Kiro hosts are shown. Escape, Close or a click outside closes the dialog without cancelling the sign-in; **Show sign-in** on the card reopens it; **Cancel sign-in** stops it.
3. The person opens the link in their own browser and signs in with the company account. The dialog closes by itself.
   The sign-in runs in one server worker. Its state (state, link, code, worker pid) is also written to `login.json` in the person's own private folder (mode 600) so that every worker answers a status poll the same way, a second worker does not start a second sign-in, and Cancel works from any worker. The link and code are removed from the file when the sign-in ends; Disconnect deletes it.
4. When the login process exits cleanly, `kiro-cli whoami --format json` must report a session; Spectrum then stores a marker (no token) in its secrets table with the Kiro identity. Spectrum never reads or stores the Kiro token: Kiro keeps it inside the person's home folder.
5. Before every request Spectrum re-checks `whoami`. A missing or expired sign-in, or a different Kiro identity than the one connected, stops the run with a message to reconnect.
6. **Disconnect** runs `kiro-cli logout` in the person's home and deletes the marker. **Test** runs the same check as step 5. A sign-in not finished within `SO_KIRO_LOGIN_SEC` (default 600) is killed.

## Per-person folders and environment

```
<SO_KIRO_ROOT>/users/<hash of email>/home/        HOME and XDG_*: this person's Kiro login, settings, chat history (mode 700)
<SO_KIRO_ROOT>/users/<hash of email>/work/c<id>/  one working folder per Spectrum conversation; --resume continues that folder's Kiro chat
```

The Kiro process gets an **allow-listed environment**: `PATH, LANG, TZ, USER, LOGNAME, SHELL, LC_*`, proxy and CA-bundle variables, plus `HOME`/`XDG_*`/`TMPDIR` pointing at the person's folder. No Spectrum, database, AWS or Anthropic variable is passed. The whole process group is killed on Stop or timeout.

## How a question runs

The evidence engine answers first where it has a playbook (free). Open-ended questions, "go deeper", and (when Kiro has tools) every open question go to Kiro, with the evidence the engine gathered as a head start. The usual guardrails apply on this path as on Claude's: the question is screened before anything starts, the answer stream and tool results are scrubbed of credentials, the SQL guard runs inside Spectrum's tool server, and a person who is not an administrator never receives a dollar field (Kiro's unit is credits, not dollars).

* **Tools (default, `SO_KIRO_TOOLS=1`).** Spectrum's own read-only MCP server (the one Claude uses) is written for the run to `<work folder>/.kiro/settings/mcp.json`, and only its tools are trusted (`--trust-tools=@spectrum`, or `@spectrum/<tool>` for those the message's intent allows). Kiro can query the warehouse and Jira read-only; it cannot run a shell command or touch files, and it cannot stall on an approval prompt. `--require-mcp-startup` makes a tool-server failure visible; the run is then retried once without tools. `SO_KIRO_TOOLS=0` trusts nothing (`--trust-tools=`): text answers only. See the known limit in `docs/guardrails.md` about the database password variable in that file.
* **Limits.** `SO_KIRO_MAX_CALLS` (default 30) tool calls, `SO_KIRO_RUN_SEC` (default 600) seconds. In Fast mode Kiro is told the smaller numbers (`SO_KIRO_FAST_TURNS`, `SO_KIRO_FAST_TIME_SEC`); the tool server and the process still stop at the full limits (see `docs/kiro-parity.md`, decision 6).
* **Standards.** The rules, checks and bookkeeping Kiro shares with the Claude path, and what it does not have, are listed in `docs/kiro-parity.md`.
* **Steps.** Queries, charts, files, plans and questions the tools record are shown as the run goes. With `SO_KIRO_STREAM=json` Kiro's `--output-format stream-json` is also read so each tool call shows as a step; it is off until a real sample from your Kiro has been checked with `probe_stream.sh`.
* **Model.** `SO_KIRO_MODEL` (optional, one id for everybody) is passed as `--model`. See "Model picker" for the per-person choice.

## Credits

Kiro reports credits through its own `/usage` command, which Spectrum runs on the V2 engine (`--agent-engine=v2`; on V3 the same words would be a billed prompt). It is read per person, cached `SO_KIRO_USAGE_TTL` seconds (default 60), and an answer that does not parse is shown as unavailable, never guessed. The ceiling is the plan's own limit, capped by `SO_KIRO_CREDIT_LIMIT` (default 1000); when Kiro reports only a percentage the figures are marked approximate.

* Before a run: credits used up (at or below `SO_KIRO_CREDIT_RESERVE`, default 0) stop the run; 80% and 95% show a notice.
* After a run: the credits that run used are read from the person's own Kiro session files (exact) or, failing that, from the `/usage` difference; if neither is known no per-run figure is shown (never 0). Each run's figure is written to the audit log (`KIRO_CREDITS`) and feeds "used from this app" (today, this month, last question).
* The Usage details view (`GET /copilot/usage/details`) and the run panel show credits first, tokens only where measured. Everyone sees credits and tokens; dollars are for administrators only.

## API

All under `/api/v1/copilot`, capability `analysis.run`: `GET /engine` (`{engine, default, locked, choice, claude: {connected...}, kiro: {connected...}}`), `PUT /engine {engine}` (403 when locked), `GET /kiro/status`, `GET /kiro/usage[?refresh=true]`, `GET /kiro/usage/run?since=`, `POST /kiro/login/start`, `GET /kiro/login/status`, `POST /kiro/login/cancel`, `POST /kiro/test`, `DELETE /kiro`, `GET /usage/details`; and, only for the optional picker, `GET /kiro/models`, `PUT /kiro/model`.

## The full engine (default from 1.31.28)

From 1.31.28 a Kiro question runs on the **Data Analysis Agent engine**, the one a person on Claude gets: the same intake, plan, tool server (about 122 tools: discover, queries, datasets, charts, documents, dashboards, memory, skills), the same critics, grade and one repair run, the same Memory Off / On / Learn and the same bookkeeping. Kiro is only the model process. `SO_KIRO_ENGINE=light` returns to the lighter agent described above (Spectrum's own 48 read-only tools); nothing else changes.

The full engine is used when all of these hold, which are the conditions that give a Claude user this engine, without the Claude token: live mode, `SO_DAA_BRIDGE` not 0, `SO_ANALYST_ENGINE` not `spectrum`, `SO_DAA_LIVE` not 1, `SO_KIRO_TOOLS` not 0, `SO_KIRO_ENGINE` not `light`. `GET /copilot/kiro/status` shows `engine: {path, setting, reason}` and `GET /copilot/budget` shows `capabilities` (what the answer settings can do now); the page reads those, so Learn is selectable on the full engine and greyed out on the lighter one.

How one turn runs (`app/daa_bridge/kiro_driver.py`, `kiro_adapter.py`):

* **Folder.** `<SO_KIRO_ROOT>/users/<hash>/work/d<engine conversation>-<session>/`, one per engine session of a conversation. A later message uses the same folder with `--resume`. When the engine starts a fresh session (a long conversation rolls over, or the earlier turns ran on Claude) a new folder is used, seeded with the conversation's structured summary unless Memory is Off, and the old folders of that conversation are removed.
* **Tool server.** `<folder>/.kiro/settings/mcp.json` (mode 600, removed after the run) names one server, `oracle`: `app.daa_bridge.mcp_entry`, the entry the Claude path starts, with the same environment (`runtime.mcp_server_env`: the run's plan, the one target, the person, the password variable of that target only). Three more variables are set for Kiro: `DAA_EVENTS_FILE` (the run log), `DAA_HARD_CAP=1` and `DAA_DENY_TOOLS`.
* **Command line.** `kiro-cli chat --no-interactive --trust-workspace --require-mcp-startup --trust-tools=<list> [--output-format stream-json] [--model <id>] [--resume] "<prompt>"`. The trust list is `@oracle` when nothing is withheld, else `@oracle/<tool>` for every tool except the ones withheld for the message (the same list Claude gets as `--disallowedTools`). Kiro's own process gets the person's Kiro environment only (no Spectrum, database or Anthropic variable).
* **Prompt.** The engine's system text, then the brief and the question, as one argument. See "Long prompts".
* **Steps and cards.** Kiro prints text, not tool events. The tool server writes a run log (one line when a tool starts, one with the exact result text when it returns; mode 600, in the folder above, removed after the run) and the adapter turns it into the stream the runner already reads. So steps, query cards, datasets, charts, files, questions and the evidence trail are built by the same code as on Claude. With `SO_KIRO_STREAM=json` only the text is taken from Kiro's stream; tool facts still come from the run log.
* **Limits.** Kiro has no `--max-turns`. The tool server refuses calls after the plan's tool-call limit with "answer now"; after three refused calls Kiro is stopped and the answer says the limit was reached. The time limit and Stop end the adapter, which stops Kiro's whole process group. `SO_KIRO_FULL_MAX_CALLS` and `SO_KIRO_FULL_RUN_SEC` (unset by default) put a ceiling under the engine's own plan. A withheld tool is also refused inside the tool server, whatever Kiro does with the trust list.
* **After the answer.** The same critics and grade; in Deep one repair turn in the same Kiro chat (`--resume`), and the model critic as one text-only Kiro call in a scratch folder (`SO_KIRO_CRITIC=0` turns that one off). Both use Kiro credits. Usage: one `so_llm_usage` row per answer, `engine=kiro`, `route=kiro:<mode>` (plus `(error)`, `(cancelled)`, `(stopped)`), Memory mode, cost 0; credits from Kiro's session files as before (`KIRO_CREDITS`), and "not reported" when Kiro wrote none. The credit reserve stops a run before it starts, as on the lighter path.
* **Fallback, never silent.** When the full path cannot start (the tool server did not start: exit 3; the CLI rejects an option; the engine cannot be loaded) the lighter path answers the same message and a notice says so, with the reason (`kiro_full_fallback`, audit `KIRO_FULL_FALLBACK`). A run that has begun (a tool ran or text arrived) is never restarted on the other path; its error is shown once.

### What to check on a real Kiro

Nothing in the full path has run against a real Kiro. After installing, as one person on DEV:

1. **Tools start.** Ask "which tables hold contact data?". Expect steps to appear and no fallback notice. A notice naming the tool server means `--require-mcp-startup` failed: run `python -m app.daa_bridge.mcp_entry --selftest` with the environment of `mcp.json` (copy it during a run).
2. **A query runs.** The step shows the SQL and rows, and the answer cites a `DQ-` id.
3. **A dataset is saved.** Ask to "extract last week's rows of <table> and count by day": a dataset card appears and a follow-up can use it.
4. **A workbook is built.** Ask for "an Excel workbook of that with a chart": a file card appears and downloads; "Checks on this answer" lists nothing about the file.
5. **Learn records a fact.** With Memory = Learn, say "from now on use LOAD_DT as the load date of <table>", then in a NEW chat ask about that table: the plan mentions the remembered decision. With Memory = Off, repeat: nothing is remembered.
6. **Follow-up.** A second message in the same chat continues (Kiro `--resume`). If Kiro answers as if it had never seen the chat, `--resume` did not pick the folder's chat up: tell us; the summary seeding covers it only at a fresh session.
7. **Stop and limits.** Press Stop during a long step: the run ends within a few seconds and `ps` shows no `kiro-cli` or `mcp_entry` for you.
8. Note the time to the first step and the credits of one simple and one report question.

If any of 1 to 4 fails for everyone, set `SO_KIRO_ENGINE=light` and restart: people are back on the lighter agent at once.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `SO_INSIGHT_ENGINE` | claude | the default engine for people who have not chosen: `claude` or `kiro` |
| `SO_INSIGHT_ENGINE_LOCK` | off | `1` pins `SO_INSIGHT_ENGINE` for everyone; nobody can switch |
| `SO_KIRO_BIN` | `/opt/kiro-cli/bin/kiro-cli` | the CLI (installed once) |
| `SO_KIRO_ROOT` | `<SO_DATA_DIR>/kiro` | per-person folders; keep it outside the code tree |
| `SO_KIRO_START_URL`, `SO_KIRO_REGION` | company start URL, us-east-1 | device sign-in |
| `SO_KIRO_LOGIN_SEC` | 600 | a sign-in not finished by then is stopped |
| `SO_KIRO_ENGINE` | full | `full`: Kiro drives the Data Analysis Agent engine (see "The full engine"); `light`: Spectrum's lighter Kiro agent, as before 1.31.28 |
| `SO_KIRO_FULL_MAX_CALLS`, `SO_KIRO_FULL_RUN_SEC` | unset | optional ceilings on the full engine's own tool-call and time plan |
| `SO_KIRO_CRITIC` | 1 | the model critic in Deep on the full engine (one text-only Kiro call, extra credits); 0 = deterministic critics only |
| `SO_KIRO_TOOLS` | 1 | Spectrum's read-only tools for Kiro (0 = text only) |
| `SO_KIRO_MAX_CALLS`, `SO_KIRO_RUN_SEC` | 30, 600 | tool-call and time limits per run |
| `SO_KIRO_FAST_TURNS`, `SO_KIRO_FAST_TIME_SEC` | 8, 240 | the limits Kiro is told in Fast mode (stated in the prompt; not enforced by the tool server) |
| `SO_KIRO_REUSE` | 1 | the same question in the same chat inside the reuse window (`SO_CLAUDE_CACHE_MIN`, 60 minutes) returns the earlier Kiro answer and spends no credits; never for live-status questions or answers with a chart or file; 0 = always run |
| `SO_KIRO_STREAM` | off | `json` reads Kiro's stream-json events as steps (verify with `probe_stream.sh` first) |
| `SO_KIRO_MODEL` | none | one `--model` id for every run |
| `SO_KIRO_CREDIT_LIMIT`, `SO_KIRO_CREDIT_RESERVE` | 1000, 0 | credit ceiling, and the amount left when runs stop |
| `SO_KIRO_USAGE_TTL` | 60 | seconds a `/usage` reading is reused |
| `SO_KIRO_MODEL_PICK` | off | the optional model picker below |

## Model picker (optional, unverified, off by default)

Set `SO_KIRO_MODEL_PICK=1` to show a **Model** drop-down in the Kiro card: **Auto** (default; Spectrum picks the cheapest adequate model per question) or a model from the list. The choice is stored per person on the server (table `so_kiro_prefs`). When it is on, a run passes `--model <id>` for that run only (replacing `SO_KIRO_MODEL`); Auto chooses by a fixed rule table (question kind from `intent_router`, the Fast/Deep mode, and input size; no extra model call). The table, tiers and list are in `config/kiro_models.yaml` and can be edited without code. When it is off, the command line is exactly what it was without this feature.

**Not verified.** The per-run `--model` flag and the model ids come only from third-party pages. `kiro-cli chat --list-models --format json` has not been run on this server, so the picker shows the configured fallback list and says "list not verified" in the card. Before turning it on, run `kiro-cli chat --help` and `kiro-cli chat --list-models` as a signed-in person, and put the ids that command prints into `config/kiro_models.yaml`. If a run fails because of a model, choose Auto (or turn the switch off).

## Verified / unverified, in short

Running on the production server: sign-in, status, disconnect, credits (`/usage` and session files), tools through `mcp.json`, the one-shot chat. Not verified: `SO_KIRO_STREAM=json` (needs a sample), the model picker above, and Kiro behaviour on versions other than the one installed there. The full engine (1.31.28) is tested only with a stand-in Kiro that calls the real tool server; see "What to check on a real Kiro".

## Long prompts

A question may be up to 32,000 characters. Kiro receives the prompt as one command-line argument, which Linux caps at about 128 KB, so `providers.fit_kiro_prompt` keeps the whole prompt under 100,000 bytes: when it is larger, the instructions, evidence and attached text in front of the question are shortened with a visible marker and the person sees a notice; the question itself is cut only if it cannot fit alone (possible only with very wide characters), and the notice says so.

On the full engine the prompt is the engine's system text plus the brief plus the question. `kiro_driver.fit_prompt` keeps it under the same 100,000 bytes, in this order: everything in one piece; else the system text is written to a private file of the run and served by the tool `read_instructions` (registered only for such a run; the prompt tells Kiro to call it first) while the brief and the question go in the prompt; else the brief is shortened with a visible marker; the question itself is cut only when it cannot fit alone. Each step is shown to the person as a status line. Whether a real Kiro reliably calls `read_instructions` first is not verified; the measured size of the system text on your server decides whether this case ever arises (see "What to check").
