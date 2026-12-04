# Kiro and Claude: the same standards

Audit of 2026-11-22 (release 1.31.25). It compares what the Insight Agent applies on each engine and says, for every standard, whether Kiro has it today.

**1.31.28 changes the answer to the largest difference.** Kiro now drives the Data Analysis Agent engine by default (decision 1 below is decided and built). The section "Kiro on the full engine (1.31.28)" at the end says what is now the same, what is still different and why, and what is not verified. The table and decisions below describe the lighter Kiro path, which is still in the code as `SO_KIRO_ENGINE=light` and as the automatic fallback.

There are three paths, not two:

| Path | Code | Used when |
| --- | --- | --- |
| **Spectrum's own Claude agent** | `app/copilot/claude_direct.py`, driven by `providers.HybridProvider` | Claude is the engine and the Data Analysis Agent engine is not used (`SO_ANALYST_ENGINE=spectrum`, or it is unavailable) |
| **Data Analysis Agent engine (Claude)** | `app/daa_bridge/*` around `backend/daa/claude_runner.py` | Claude is the engine (the default when a person has connected Claude) |
| **Kiro** | `providers.KiroProvider`, `app/copilot/kiro_cli.py` | `SO_INSIGHT_ENGINE=kiro` |

Kiro is built on the first path: it sends Spectrum's own agent prompt and uses Spectrum's own read-only tool server (48 tools). It does not drive the Data Analysis Agent engine. That is the largest difference and it is a decision, not a defect (see "Needs a decision").

Status words: **Applied** (was already the same), **Fixed** (made the same in 1.31.25, with a test), **Decision** (not the same; needs your call), **N/A** (does not apply to this engine).

## Summary

Of the 40 standards in the table:

* 27 were already applied on the Kiro path;
* 10 were missing or partial and are fixed in this release, each with a test;
* 3 exist only in the Data Analysis Agent engine, so neither Kiro nor Spectrum's own Claude agent has them (decisions 1 to 3).

Four more points need your call (decisions 4 to 7).

Nothing in sign-in, credits, the tool server, the trust list or the Kiro command line was changed. `tests/test_so_kiro_models.py::test_command_line_is_unchanged_when_the_picker_is_off` still passes unchanged. What changed is the text of the prompt, what the server checks after the answer, and bookkeeping.

## The table

| # | Standard | Spectrum's Claude agent | Data Analysis Agent engine | Kiro before | Kiro now |
| --- | --- | --- | --- | --- | --- |
| 1 | System prompt and method (who it is, the tools, the method steps, the answer layout) | `claude_direct.system_prompt` | its own runner prompt plus `routing.preamble_extra` | Applied with tools (the same function, inside the prompt). Without tools: a one-line role only | **Applied** with tools. Without tools see rows 2 to 4 |
| 2 | Security section (`app/security/prompt.py`) | In the system prompt. Missing from the no-tools prompt | In the system prompt | With tools: yes. Without tools, and on the retry after the tools fail: **missing** | **Fixed**: in every Kiro prompt, including the retry. Also added to Claude's no-tools prompt |
| 3 | Voice rules (`voice.VOICE_RULES`) and the untrusted-text rule | In the system prompt | In the system prompt | With tools: yes. Without tools: missing | **Fixed** (same change as row 2) |
| 4 | Fast / Deep note and Summary / Detailed note | **Not sent** (only the Fast limits apply; see Decision 5). Detailed is sent from 1.31.25 | Sent as a session note | With tools: sent. Without tools: missing | **Fixed**: sent in both shapes. Summary and Fast / Deep text is byte for byte what it was |
| 5 | Detailed standard (the long form, one shared text in `app/copilot/depth.py`) | From 1.31.25 | From 1.31.25, as an instruction of its own | The old one-sentence note | **Fixed**: the same text, same heading |
| 6 | Intent routing (`intent_router.classify`) and the `route` event | Yes | Yes | Yes with tools | **Applied** |
| 7 | Tools withheld per intent | `--disallowedTools` | `--disallowedTools` | The trust list leaves the withheld tools out (`--trust-tools=@spectrum/<tool>,...`) | **Applied**. Note: on Kiro a withheld tool is "not trusted", which in a non-interactive run means it cannot run. This was not re-proved against a real Kiro in this audit |
| 8 | Prompt never names a tool the message cannot call (`tools_note`) | Yes | Yes | Yes (same function) | **Applied**. The new Detailed text names no tool, with a test |
| 9 | Slash skills and the person's own skills | Skill index in the system prompt; `/slug` expanded | Its own skill engine (compiled skills, quality gates, learning) | Index in the prompt; `/slug` expanded; a `/slug` message always goes to Kiro | **Applied** for Spectrum's skills. The Data Analysis Agent's compiled skills are Decision 1 |
| 10 | Method playbooks (`methods.block`: root cause, reconciliation, ...) | Yes | Yes | Yes with tools | **Applied** |
| 11 | Plan card | From the `plan` tool call | From its planner | From the `plan` tool (side channel) | **Applied** |
| 12 | Clarifying questions (`ask_user` card) | Yes | Yes | Yes, with its own paragraph in the prompt | **Applied** |
| 13 | Evidence trail: query ids, "How was this determined" | `provenance` and `how` in the answer | Yes | Yes (queries from the tools' side channel) | **Applied**. Without `SO_KIRO_STREAM=json` the step list shows queries, charts and files, not every tool call |
| 14 | Charts, report files, datasets | Tools of Spectrum's server | Its own much larger set (documents, dashboards, visuals, images) | Spectrum's server | **Applied** for what Spectrum's server has. The rest is Decision 1 |
| 15 | Automatic document from an answer (`report_from_answer`, fidelity gate) | No such tool; Export button and `write_report` | Yes | No such tool; Export button and `write_report` | Same as Spectrum's Claude agent. **Decision 1** |
| 16 | Draft self-check before answering (`critique` tool: every figure traces to a result) | Tool plus method step 9 | `curate` and `critique` tools | Same tool, same step | **Applied**. From 1.31.25 the tool also reports Detailed gaps when Detailed is chosen |
| 17 | Server check after a Deep answer (`modes.deep_check`: Deep ran no query, or one without a cross-check) | Yes | Yes (through Hybrid) | **Missing** | **Fixed** for runs that have tools |
| 18 | Server check after a Detailed answer (thin sections, findings without a number or a query) | From 1.31.25 | From 1.31.25, inside its critique layer | n/a | **Fixed**: same check, same notice |
| 19 | Checks after the answer that need no model call (figures against the run's results, chart sanity, file claims against the file, the Detailed check), findings shown under the answer | From 1.31.27 (`app/copilot/answer_checks.py`) | Yes, in its critique layer (plus the SQL critic, the model critic and the A to D grade) | From 1.31.27, the same checks | **Fixed** (was Decision 2). One bounded repair pass only when the person chose Deep; its status line says it uses extra credits or tokens. Thinking = off turns the checks off |
| 20 | Voice scrubber on the streamed and final text; a `{verified}` label needs a query id this run produced | `voice.Scrubber` | `voice.Scrubber` | `voice.Scrubber` | **Applied**, now with an end-to-end test |
| 21 | Chat guard: credentials removed from the message, credential requests refused without calling the model, output and stream scrubbing, rate limit | In `/copilot/ask` for every engine | Same | Same | **Applied** |
| 22 | Tool-result guard (secrets masked, credential columns withheld, instruction-like rows fenced) | In Spectrum's tool server | In its tool server | Spectrum's tool server | **Applied** |
| 23 | Usage row per answer (`so_llm_usage`: who, route, Memory mode) | Yes | Yes | **Missing** (only the audit rows) | **Fixed**: `engine=kiro`, `route=kiro:<mode>`, cost 0; local and reused answers too |
| 24 | No dollar field for a non-administrator | `budget.scrub` on every event | Same | Same | **Applied** (existing test) |
| 25 | Spend limit | Monthly dollar cap, estimate before the run, 80% and 100% notices | Same | Kiro credits: stop at the reserve, 80% and 95% notices, per-run credits | **Applied** in Kiro's own unit (credits). Not changed |
| 26 | Evidence engine first (free), the model only when it adds something | `providers.route` | Same | Same function | **Applied** |
| 27 | Reuse of an earlier answer to the same question (same person, chat, history, mode, depth, links; never a live-status question) | Yes | Its own result reuse | **Missing** | **Fixed**. An answer with a chart, file or question card is not kept. `SO_KIRO_REUSE=0` turns it off |
| 28 | "Auto chose Fast / Deep" line and the mode in the answer envelope | Yes | Yes | Missing | **Fixed** |
| 29 | Stop | Kills the process, records the spend | Stop file | Kills the process group | **Applied**; a stopped run now also writes its usage row |
| 30 | Time limit | `time_budget_sec` | Its own | `SO_KIRO_RUN_SEC` | **Applied**. From 1.31.27 Fast shortens it on Kiro too (240 s): was Decision 6 |
| 31 | Error messages without secrets | `_safe` | Yes | `_scrub`, plus the chat guard | **Applied** |
| 32 | Tools died mid-run | One retry with fresh tools | Follow-up button | One retry without tools, with a notice | **Applied** (different recovery, both honest). The retry prompt now carries the rules (row 2) |
| 33 | Audit | `CLAUDE_DIRECT`, `ASK`, `ANSWER` | `DAA_RUN` | `KIRO_RUN`, `KIRO_CREDITS`, `ASK`, `ANSWER` | **Applied** |
| 34 | Run trace line (ids and counts, no text) | Yes | Yes | Missing | **Fixed** |
| 35 | One run at a time per person (`gate.gated`) | Yes | Yes | Yes | **Applied** |
| 36 | Conversation carry-over (last pipeline, queries already run, recent turns) | Yes | Yes | Yes; a resumed Kiro chat also keeps its own history | **Applied** |
| 37 | Memory Off | No carry-over of the last pipeline and queries | Also no knowledge read or written | No carry-over | **Applied** for what this path has |
| 38 | Memory Use / Learn: learned knowledge (`daa_knowledge`: tables, joins, corrections, answer grades) read and written | **Not on this path** | Yes | **Not on this path** | **Decision 3** |
| 39 | Database links the person approved | Notes in the prompt, guard allows only those | Same | Same (same prompt, same tool server) | **Applied** |
| 40 | Attachments as fenced data | Yes | Yes | Yes | **Applied** |

## What "memory" means on each engine

* **Data Analysis Agent engine.** Off: nothing is read or written. Use: what was learned earlier (which tables answer which question, joins, corrections you gave, graded answers) is read. Learn: it is also written after each run.
* **Spectrum's own Claude agent and Kiro.** There is no learned knowledge. Off only stops the carry-over of the last pipeline and query ids into the next question. Use and Learn behave the same as each other. The Memory switch is recorded on the usage row for all three, so reports can compare.

## Needs a decision

1. **Should Kiro drive the Data Analysis Agent engine?** Today Kiro has Spectrum's tool server (48 read-only tools). The Data Analysis Agent engine has 122 tools (documents, dashboards, visuals, memory, skills that learn) and a runner written around the Claude CLI: its stream format, `--disallowedTools`, session resume, `--max-budget-usd`, token cost, the vault of Claude tokens, the repair pass. Making Kiro drive it means: a runner adapter for Kiro's stream (only partly known: `SO_KIRO_STREAM=json` is still marked unverified), a second trust list for 122 tool names, a mapping from credits to the engine's budget rules, per-person Kiro homes inside the engine's own user model, and a full regression run on a real Kiro. Risks: write-capable document and memory tools become reachable from a model whose tool-permission behaviour we have verified only through `--trust-tools`; the engine's cost controls are in dollars and Kiro reports credits after the run; a long report run can spend many credits with no cap inside the run. Estimate: several days of work plus testing on the server. Not built.
2. **Critics after every Kiro answer: decided and done in 1.31.27.** The critics that need no model call now run on Kiro answers and on Spectrum's own Claude agent when Thinking is not off: every figure in the answer against the query results and tool results of the run, chart sanity, what the answer claims about a file against the file read back from disk, and the Detailed check that already existed. Findings are listed under the answer ("Checks on this answer"). They report and never rewrite. A repair pass runs only when the person chose Deep (not when Auto picked it), once, with at most 6 tool calls and 180 seconds, in the same Kiro chat; the status line says "it uses extra Kiro credits". Not moved: the SQL critic and the A to D grade, which need the Data Analysis Agent engine's SQL log and evaluation tables.
3. **Memory Learn on Kiro.** Reading learned knowledge could be added as a tool of Spectrum's server (read-only, low risk). Writing it means Kiro runs change what later Claude runs are told; a wrong lesson from one engine would mislead the other. Suggest read-only first, if wanted.
4. **Kiro without tools (`SO_KIRO_TOOLS=0`) and Detailed.** The Detailed standard asks for measurement. Without tools Kiro can only write the sections from the evidence and list the rest as not verified; the Detailed check will often flag such answers. Options: leave as is, or skip the check when tools are off.
5. **Fast / Deep and Summary notes on Spectrum's own Claude agent.** This audit found that path never receives them (Kiro and the Data Analysis Agent engine do). Only the Detailed standard was added there, because sending the Summary note would shorten every default answer on that path and you asked that Summary and Fast stay exactly as they are. Say if you want them sent.
6. **Fast limits on Kiro: decided and enforced in 1.31.27.** In Fast the tool server is started with at most 8 tool calls and 240 seconds (`mcp_server.mcp_config` `max_calls` / `budget_sec`, the numbers Claude's Fast uses: `SO_CLAUDE_FAST_TURNS`, `SO_CLAUDE_FAST_TIME_SEC`; `SO_KIRO_FAST_TURNS` / `SO_KIRO_FAST_TIME_SEC` override them for Kiro), and the Kiro process itself is stopped at the Fast time. Auto and Deep keep `SO_KIRO_MAX_CALLS` and `SO_KIRO_RUN_SEC`. The Kiro command line is unchanged: the limits travel in the tool server's environment. The tool-call limit is a nudge the tool server adds to its results from 80% of the budget (as on the Claude path, where the CLI's `--max-turns` is the hard stop); Kiro has no such flag, so on Kiro the hard stop is the time limit.
7. **Reuse on Kiro is on by default.** It follows Claude's rule and saves credits, but it is new behaviour: the same question in the same chat inside the reuse window (`SO_CLAUDE_CACHE_MIN`) returns the earlier text. Set `SO_KIRO_REUSE=0` if you would rather every question runs.

## What is prompt and what is code

A prompt is an instruction; a model can still do less than it says. This matters most for Detailed.

| Enforced by code (holds whatever the model writes) | Prompt only (the model is asked) |
| --- | --- |
| Which tools can run (trust list, deny list, read-only guard, row caps) | Following the method steps, planning first |
| Credential removal and refusal, tool-result guard, output scrubbing | The security section's wording (the guards above are the enforcement) |
| Voice scrubber; `{verified}` downgraded without a real query id | Labelling every finding |
| Deep check, Detailed check: a notice and a line under the answer | Actually running a baseline comparison, testing an alternative, writing long sections |
| Usage row, audit, trace, reuse, stop, time limit, credits stop | Calling the draft self-check before answering |

The Detailed check reports; it does not rewrite the answer and it cannot make a model investigate more. It tells you, and through the draft self-check tool it tells the model before it sends.

## Tests

`backend/tests/test_so_kiro_parity.py` (a synthetic `kiro-cli` script records its arguments and prints a prepared answer; nothing is a capture of the real tool):

* the rules in a run without tools; Detailed reaching Kiro; eight question and context cases where every standard section of Claude's prompt is in Kiro's prompt, and withheld tools are not on the trust list;
* voice rules on Kiro's final text; the usage row; reuse and its off switch; the Detailed check on a thin and a good answer; the Deep check; the Auto line.

`backend/tests/test_so_detailed.py` covers the Detailed standard for all three engines.

## 1.31.27 additions

* `backend/tests/test_so_run_end_truth.py`: the checks flag an invented figure, a chart whose labels and values do not line up and a false file claim; findings are shown; the repair runs once and only when Deep was chosen; Thinking off turns the checks off; Fast reaches the tool server as 8 calls and 240 seconds for Kiro and for Spectrum's Claude agent, and Auto / Deep keep the configured budget.
* A Kiro run that fails or is stopped writes its usage row with the route marked (`kiro:fast(error)`, `kiro:deep(cancelled)`); an exception inside the Kiro stream becomes one plain-word error.
* `file_info` (reads a built file back) is a tool of Spectrum's server, so Kiro has it whenever a file tool is open for the message.

## Not verified

* Nothing here ran against a real Kiro. The prompt is longer in Detailed (about 3,700 characters more); whether Kiro follows it as well as Claude does is not measured.
* That an untrusted tool cannot run in a real non-interactive Kiro session (row 7) rests on the earlier server work, not on this audit.
* The tool-call count and the "Auto chose" line were checked through the fake CLI only.
* 1.31.27: the checks, the repair pass and the Fast limits were tested with stand-in tools and unit tests, not with a real Kiro. How often the figure check flags a correct answer on real data (a figure the model derived itself) is not measured; it reports as a warning unless most prose figures are untraceable.

## Kiro on the full engine (1.31.28)

A person on Kiro said: "I dont see features like claude like Memory on of learn deep etc and other features", and "No need behind a switch I need those features for KIRO". So this is on by default whenever the person's engine is Kiro and the server would give a Claude user the Data Analysis Agent engine. `SO_KIRO_ENGINE=light` (default `full`) returns to the lighter path. Mechanics: `docs/kiro-connection.md`, "The full engine".

**How it is the same engine and not a copy.** A run has three parts: prepare (intake, brief, plan, modes, memory block, prompt, system text, tool permissions), the model process with the tool server, and post-run (answer, artifacts, critics, grade, repair, learn, checkpoint, save, usage). Only the middle part is model-specific. The runner reaches it through four functions (the command line, the process environment, the credential, the model critic); for a Kiro run those four are answered by `app/daa_bridge/kiro_driver.py`, and everything else is the code a Claude run executes. A small adapter process (`kiro_adapter.py`) starts `kiro-cli` and writes the stream the runner already reads; tool facts come from a run log the tool server itself writes, because Kiro prints text and not tool events.

| # | Standard (numbers from the table above) | Lighter Kiro path | Kiro on the full engine |
| --- | --- | --- | --- |
| 1 | System prompt and method | Spectrum's agent prompt | **Applied**: the engine's own system text and `routing.preamble_extra`, inside the prompt. One paragraph differs: the tool-naming note says "use each tool by the name the server lists" |
| 7 | Tools withheld per intent | Trust list | **Applied**, twice: the trust list leaves them out (same deny list as Claude's `--disallowedTools`), and the tool server refuses a call to one (`DAA_DENY_TOOLS`), with a test |
| 9 | Skills | Spectrum's skills only | **Applied**: the engine's compiled skills, quality gates and skill learning |
| 11, 12 | Plan card, clarifying questions | Side channel | **Applied**: the engine's brief and `ask_user` (the question set is posted, the turn ends, the answers come as the next message) |
| 13 | Evidence trail | Queries, charts, files only | **Applied**: every tool call is a step (from the tool server's run log), with query cards and `DQ-` ids |
| 14, 15 | Charts, files, datasets, documents, dashboards, `report_from_answer` | Spectrum's server only | **Applied**: the full tool set (about 122 tools) |
| 16 to 19 | Draft self-check, checks after the answer | Deterministic checks | **Applied**: `curate` and `critique` tools, the number, SQL, contract, visual and file-claim critics, the A to D grade, one repair run in Deep (a second Kiro turn in the same chat) |
| 23 | Usage row | `kiro:<mode>` | **Applied**: same row; a run that fails, is stopped or loses its client is recorded too |
| 25 | Spend limit | Kiro credits | **Applied** in credits (reserve before the run, 80% and 95% notices, per-run credits). See "still different" |
| 27 | Reuse of an earlier answer | Yes | **Not used**, as on Claude's Data Analysis Agent engine (its answers carry charts and files a text copy would drop) |
| 29, 30 | Stop, time limit | Process group killed | **Applied**: the runner stops the adapter, which stops Kiro's process group; the plan's time budget applies |
| 36 to 38 | Carry-over, Memory Off / On / Learn | Chat carry-over only; Learn greyed out | **Applied**: Off reads and writes nothing; On reads what was learned; Learn also writes (`daa_knowledge`, decisions, preferences, recall index, answer grades). Checkpoint and continuation, rolling summary and session rollover included. Learn is selectable in the page (server capability flag) |
| 21, 22, 24, 31, 35, 39, 40 | Chat guard, tool-result guard, SQL guard, PII masking, storage policy, no dollars, one run at a time, approved links, attachments | Applied | **Applied**: the router-level guard is the same code for every engine; the tool-result guard, SQL guard and credential-column refusal are inside the Data Analysis Agent's tool server |

**Still different, and why**

* **The model critic** (Deep) is a text-only Kiro call in a scratch folder instead of a `claude -p` call. It uses credits. `SO_KIRO_CRITIC=0` turns it off; the deterministic critics and the repair still run.
* **Tool-call limit.** Claude Code stops itself at `--max-turns`. Kiro has no such option, so the tool server refuses further calls and, after three refused calls, Kiro is stopped. The first refused call is shown as one failed step.
* **Cost controls are credits, not dollars.** The engine's `--max-budget-usd` has no Kiro equivalent; credits are known after the run. What bounds a run is the plan's tool-call limit, its time budget, and the credit reserve checked before the run. A long report run can therefore spend many credits; `SO_KIRO_FULL_MAX_CALLS` and `SO_KIRO_FULL_RUN_SEC` set a ceiling if wanted.
* **Model and effort.** Claude's model and effort settings do not apply. The person's Kiro model pick is honoured when `SO_KIRO_MODEL_PICK=1`.
* **Thinking for the message.** On Kiro the Thinking choice sent with the message (off, check, deep) is passed to the engine for that run. On Claude's engine path that per-message value is not passed today (the engine uses the conversation, personal or office default); that was left exactly as it is.
* **Session.** Claude keeps a transcript per session id. On Kiro a session is a folder; a fresh session is a fresh folder seeded with the conversation summary (nothing with Memory Off).
* **A conversation that changes engine.** Claude after Kiro: Claude cannot resume a Kiro session and the runner's existing "could not be resumed" retry starts a fresh one with the summary. Kiro after Claude: a fresh Kiro chat with the summary, with a status line. Datasets, files, decisions and learned knowledge are in the engine's store and carry over either way.
* **Live token meter.** There is none on Kiro (no usage in the stream); the step counter and time still show.
* **A memory lesson learned on one engine is read on the other** (decision 3 above). That is now the case by design: both engines write the same knowledge store, graded by the same critics.

**Not verified (nothing ran against a real Kiro)**

| Depends on real Kiro behaviour | If it does not hold |
| --- | --- |
| Kiro calls MCP tools reliably from a long system text in `--no-interactive` mode | The answer is text without steps. Nothing detects "should have used tools"; the Deep check ("Deep ran no query") reports it. Set `SO_KIRO_ENGINE=light` if it is systematic |
| `--require-mcp-startup` exits with 3 when the tool server fails (as on the lighter path) | Fallback to the lighter path with a notice depends on that exit code. With another code the person sees "Kiro stopped (exit N)" once and can ask again |
| An option the CLI does not know is reported as "unexpected argument" or similar on standard error | Same: the automatic fallback recognises those words only |
| The prompt size. Measured here: the engine's base instructions are 18 KB and the per-message notes about 10 KB; the schema overview and the brief come on top. The limit is 100,000 bytes for one argument | Above it the instructions are served by the `read_instructions` tool and the person is told. Whether Kiro calls it first is not verified |
| `--resume` continues the chat of the current folder | A follow-up would lack Kiro's own memory of the chat. The brief still carries the engine's memory block (decisions, last work, datasets), so the engine-side context is there |
| Kiro's plain output contains only the answer (no tool chatter, no spinner text) | Extra lines would appear in the answer and could trip the number critic. `SO_KIRO_STREAM=json` (text only from the stream) is the alternative once a sample is checked |
| An untrusted tool cannot run in a non-interactive session | The tool server refuses withheld tools itself, so this no longer rests on Kiro |
| Time to first token, and credits per run with about 122 tool definitions loaded | Not measured. A report run may be slow or costly; see the ceilings above |
| The tool server's per-query learning (`knowledge.learn_from_query`) on a real query | The code path is the one Claude runs; the tests here cannot run a warehouse query (no Oracle), so they prove Learn / Off through the `remember` tool and the after-run index instead |

Tests: `backend/tests/test_so_kiro_full_engine.py` (24). A synthetic `kiro-cli` reads the `mcp.json` it is given, starts that tool server and makes scripted tool calls, so the real tool server, run log, adapter, runner, critics and provider run. Proved there: the same events as a Claude run for the same tool sequence; the command line, folder, private files and their removal; `--resume` on the next message; Learn writes and Off does not; critics and findings; at most one repair turn in Deep, in the same chat; a withheld tool is untrusted and refused; the tool-call limit stops a runaway script; Stop kills the process; the usage row and credits ("not reported" is never 0); one error said once in Kiro's name; both start failures fall back with the notice; the default and the `light` switch; capability flags; the prompt fitting. `frontend/src/features/so/memoryLearnKiro.test.tsx` and `memoryDefault.test.ts` cover the Learn control.
