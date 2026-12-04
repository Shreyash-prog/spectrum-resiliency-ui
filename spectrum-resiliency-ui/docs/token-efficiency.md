# Token efficiency: what the old Data Analysis Agent did, what Spectrum does now

Patch 1.31.19. Measure it yourself with `bin/so tokens-report` (tokens per answer by route and by Memory mode, last 14 days).

## What the old agent's defaults were (read from `backend/daa/config.py`)

The old agent did not save tokens by having Memory on. Its code default was **Memory off** ("v7.4 … off") and **Thinking off**. What saved tokens was
independent of those two switches and is still in the engine here:

| Mechanism | Where | Effect on tokens |
|---|---|---|
| Learned knowledge (`knowledge_learning=True`): joins, date columns, term to table facts, answers, trust weights, avoid lists | `daa/knowledge.py`, `daa_knowledge` | the agent finds the right table and join without exploring the catalog again |
| Same-question reuse (`query_reuse_sec=600`) and cached catalog reads (`metadata_cache_ttl_sec=600`, `schema_overview_ttl_sec=3600`) | `daa/queries.py`, `daa/catalog.py` | repeated SELECTs and catalog reads cost no tool round |
| Deterministic critics (`critique_enabled=True`, `critic_model=""`) | `daa/critique.py` | answer checks run in code, with no model call |
| Bounded tool output (`tool_result_max_chars=50000`, `sample_values_limit=20`, `schema_overview_max_tables=150`, row caps per target) | `daa/tools.py`, `daa/mcp_server.py` | a tool result never floods the context |
| Rolling summary + session rollover (`session_rollover_messages=40`, `session_rollover_mb=6`) | `daa/memory.py` | long chats restart from a short summary |

## What Spectrum overrides (`app/daa_bridge/runtime.py` `build_config`)

| Setting | Old DAA default | Spectrum | Tokens |
|---|---|---|---|
| model | opus | `SO_DAA_MODEL`, else the budget model (sonnet) | cheaper, unchanged |
| effort | high | budget effort (default high; Fast = low) | same, lower for Fast |
| max_turns / cap | 200 / 320 | 200 / 320 (the plan only tightens) | same |
| question timeout | 10800 s | 3600 s | shorter, no more tokens |
| daily question limit | 200 | 500 | more questions allowed, not more per answer |
| **memory_default** | off | **learn** (was off in Spectrum too before 1.31.19) | **changed** |
| **thinking_default** | off | **check** | **changed**, costs no tokens (see below) |
| everything else in the table above | as listed | not overridden | identical |

## What 1.31.19 changed

* **Memory defaults to Learn** when Claude is connected, and to Use when it is not (Use reads what is already learned and learns nothing new; learning needs the live analysis engine).
  `SO_DAA_MEMORY=off|use|learn` overrides it; a person's explicit choice in the Memory switch is remembered and wins.
  This is what turns the learned-knowledge row above on for everyone by default: before, a run started with Memory off told the agent "nothing is remembered or recalled".
* **Thinking defaults to Check**: deterministic critics, no Claude call. `SO_DAA_THINKING=off|check|deep` overrides it. Deep is the one setting that adds a model call.
* The run details show `Memory: learn` and, for an answer reused from memory, `0 tokens spent, about N saved` (N is the mean of that person's last ten Claude runs; an estimate, labelled as such).
* Every usage row now records the Memory mode and the route (`local`, `reused`, `claude:fast|auto|deep`), so `bin/so tokens-report` can compare them.

## Considered and not changed (no safe, verifiable gain here)

* **Lower `tool_result_max_chars`.** A result is cut in the middle of its JSON with the note "narrow the query". With rows already capped per target, a lower cap would make the agent re-query, which spends more tokens than it saves. Needs real runs to tune.
* **Smaller `schema_overview_max_tables` or `sample_values_limit`.** Smaller prompts, but less to discover from; changes answer quality in ways only real questions can show.
* **Prompt-cache ordering.** The Claude CLI caches the stable prefix by itself; the cached share is visible per answer ("Cached input" in the run details) and in `tokens-report`.

## Not verified here

No real Claude runs were made while building this patch (no Claude and no Oracle here). The token effect of Learn is a design expectation until `bin/so tokens-report` has a week of rows
on the server: compare `claude:*` rows with memory `learn` against rows with `off` or `(not recorded)`.

## Sharing scope of Memory

* **Shared per database target, for everyone with access to that target:** learned knowledge (`daa_knowledge`: joins, date columns, term to table facts, remembered answers, trust weights) and target-level decisions.
  A fact learned on PROD/CHARTER_PEDW helps everyone who may query PROD/CHARTER_PEDW, and nobody else.
* **Private to the person:** personal preferences and modes (`daa_user_memory`), personal decisions, chats and their summaries. Memory = Off stops both reading and learning for that run.
