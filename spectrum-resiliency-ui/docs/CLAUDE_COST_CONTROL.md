# Claude cost control in the Insight Agent

Claude is the expensive path. The agent is built so that most questions never reach it. When Claude is used, it runs on a small, capped profile, and spend is held under a monthly budget (default $25).

## How a question is answered

```
question
  │
  ├─ route()  ── covered by the evidence engine? ── yes ──► evidence engine answers ($0)  ──► done
  │              (status, SLO, late/failed/zero loads, files, DQ, exports, impact, incidents,
  │               Jira, pasted SELECT, show SQL, compare week, anomalies, charts, reports, follow-ups)
  │
  └─ needs Claude? (you pressed "Go deeper with Claude", typed "deep dive:", or an open-ended question with no playbook)
        │
        ├─ evidence engine runs first anyway ($0); its answer is shown and its facts are kept
        ├─ Claude available for you? budget left above the reserve? ── no ──► evidence answer + "Claude was not used: <reason>"
        ├─ same question (you, environment, connection) in the last 60 min? ── yes ──► reuse the saved analysis ($0)
        └─ Claude runs once on the lean profile, given the gathered evidence as quoted data
              └─ cost read from Claude Code's own result event ──► monthly ledger ──► meter in the UI
```

## Where the tokens are saved

| Saving | How |
|---|---|
| Most questions use no model | The deterministic evidence engine has playbooks for the operational questions people ask every day. In the journey test, every answer was served without Claude. |
| Claude does not repeat work | The evidence engine's facts, with their query ids, are passed to Claude as quoted data with the instruction "do not re-run queries for facts listed here". |
| Small model and few steps | Model `sonnet` (not `opus`), effort `low`, at most 12 tool rounds, 5 minutes. The original DAA defaults are `opus`, effort `high`, 200 rounds. |
| One pass | DAA's automatic continuation, repair run and model critic are switched off for these runs (`single_pass`). Each of them would have been another full Claude call. |
| Reuse | An identical question from the same person, environment and connection within 60 minutes replays the saved analysis. |
| DAA's own savers stay on | Prompt caching by Claude Code (cache-read tokens are recorded), identical-SELECT reuse within a conversation, session rollover with a summary instead of a growing transcript, learned join knowledge. |

The DAA engine's ceilings can only be tightened by Spectrum (`run_question(..., limits=...)`). With `limits` absent, standalone DAA behaves exactly as before.

## What people see, and what administrators see

One model: **the enforced limit is a dollar amount per person per month, set only by an administrator. People see tokens and a percent of that allowance, never dollars.**

* **People (non-administrators).** Tokens this month in four categories (input, output, cache write, cache read) and their total, plus **percent of their monthly allowance**. The percent is `dollars spent / dollar limit`, computed on the server and not capped at 100 (102% means the allowance was passed). It is *not* tokens divided by a token limit: the four categories cost different amounts (a cache read is a tenth of an input token's price, output is five times), so a token limit would either be an estimate or let one kind of token hide another. The dollar figures are never sent: the server strips every `*_usd` field (`budget.scrub`) from `GET /copilot/budget`, from the answer stream (`engine.cost_usd`, `estimate_usd`), from saved messages, and from `POST /ai/claude/ask` and `/copilot/claude/test`. Notices and the "allowance used" message say percent, not money.
* **Per answer.** The "tokens" hover shows input, output, cache write, cache read and total for everyone, and a **Cost (admin)** row in dollars for administrators only.
* **Administrators.** Dollars spent, the limit, remaining, and per user: tokens, dollars, percent and the limit. **Users page > Claude allowance** edits any person's monthly limit, the default for everyone (`PUT /copilot/budget {"budget_usd": 40, "email": "name@company.com"}`, `"email": "*default*"` for the default), or the team pool in org scope. The meter's pencil sets the default. People can no longer raise their own cap (previously allowed); `PUT` by a non-administrator returns 403.

## How tokens and dollars are counted

Source: https://platform.claude.com/docs/en/about-claude/pricing and https://code.claude.com/docs/en/costs (both read 2026-11-13; prices change, re-check before relying on them).

* Claude Code's `--output-format json` result carries `total_cost_usd` (an estimate, computed locally from token counts at list price) and `usage` with four **disjoint** counts: `input_tokens` (uncached input only), `output_tokens`, `cache_creation_input_tokens` (cache writes; `cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens` split them) and `cache_read_input_tokens`. Spectrum stores `total_cost_usd` as the run's cost and the four counts in `so_llm_usage` (`cache_write_tokens` was added; older rows have it empty).
* **Tokens shown = input + output + cache write + cache read.** Earlier the total was input + output only, so a month dominated by cache reads looked far smaller than the work processed, and cache writes were not recorded at all.
* List prices, USD per million tokens (input / 5m write / 1h write / read / output): Sonnet 5.5 2 / 2.50 / 4 / 0.10 / 10; Sonnet 5 2 / 2.50 / 4 / 0.20 / 10; Sonnet 4 to 4.6 3 / 3.75 / 6 / 0.30 / 15; Opus 5.5 4 / 5 / 8 / 0.20 / 20; Opus 4.5 to 5 5 / 6.25 / 10 / 0.50 / 25; Haiku 4.5 1 / 1.25 / 2 / 0.10 / 5. The same table is `budget.PRICES`; it is used only when a run reports tokens but no cost, and by the tests. Worked example (Sonnet 5.5; 10k input, 2k output, 20k 5m cache write, 500k cache read): 20,000 + 20,000 + 50,000 + 50,000 micro-dollars = $0.14.
* The month is UTC calendar month (`YYYY-MM`); the window resets when it changes. In org scope, tokens and dollars are both the whole team's.
* Example reading "501k tokens, 51%": 51% is of the dollar limit, so it says nothing about 501k / 0.51 tokens; with a $25 limit it means about $12.75 spent, and the token mix decides how many tokens that was.

## Budget

* Spend comes from Claude Code's reported `total_cost_usd` and token usage. It is stored in `so_llm_usage`, with engine `local`, `reused` or `claude`.
* A Claude run starts only if at least the reserve ($0.50) is left. Below that, the evidence engine answers and the answer says why Claude was not used. At 80% the meter turns amber and answers carry a note.
* `GET /api/v1/copilot/budget` returns this month's tokens, the percent, the share of answers served without Claude, and the profile; administrators also get the dollar fields and per-user usage.
* The UI shows a meter above the conversation, a badge on each answer ("Evidence engine · 0 tokens", "Reused · 0 tokens" or "Claude sonnet · 41k tokens"), and a "Go deeper with Claude" button that appears only when Claude is available and allowance remains.

## Changing the limit (administrators)

* **Per person (default, `SO_CLAUDE_BUDGET_SCOPE=user`).** An administrator sets a person's limit, or the default for everyone, as above. It takes effect immediately; a blocked run becomes possible straight away.
* **Team pool (`SO_CLAUDE_BUDGET_SCOPE=org`).** One shared amount, administrator only.
* **Ceiling.** No limit can go above `SO_CLAUDE_MAX_BUDGET_USD` (default $200), a guard against typos such as $2500 for $25.
* Every change is audited (`CLAUDE_BUDGET_SET`, old and new amounts).
* People with no limit of their own get the saved default, else `SO_CLAUDE_MONTHLY_BUDGET_USD` (default $25).

## Settings (server environment, owned by an administrator)

| Variable | Default | Meaning |
|---|---|---|
| `SO_COPILOT_PROVIDER` | `hybrid` | `hybrid` (evidence first, Claude when needed), `investigator` (never Claude), or `claude_cli` (every question to Claude; not recommended under a budget) |
| `SO_CLAUDE_MONTHLY_BUDGET_USD` | `25` | Default monthly cap for anyone who has not set their own |
| `SO_CLAUDE_MAX_BUDGET_USD` | `200` | Highest cap anyone can set |
| `SO_CLAUDE_BUDGET_SCOPE` | `user` | `user`: each person has the budget (matches per-user Claude seats). `org`: one shared pool |
| `SO_CLAUDE_RESERVE_USD` | `0.50` | Minimum remaining to start a Claude run |
| `SO_CLAUDE_MODEL` / `SO_CLAUDE_EFFORT` | `sonnet` / `high` | Model and effort for escalations (`haiku` is cheaper still) |
| `SO_CLAUDE_MAX_TURNS` / `SO_CLAUDE_TIME_SEC` | `30` / `600` | Tool rounds and time per Claude run |
| `SO_CLAUDE_CACHE_MIN` | `60` | Reuse window in minutes (`0` turns reuse off) |
| `SO_CLAUDE_AUTO_ESCALATE` | `1` | `0`: Claude only when someone presses "Go deeper with Claude" |

Tightest setting for a small budget: `SO_CLAUDE_AUTO_ESCALATE=0` and `SO_CLAUDE_MODEL=haiku`.

## What is not measured here

Claude's price per token is set by Anthropic, and plan terms differ; the ledger trusts Claude Code's reported cost. Spend outside this app (for example someone using their Claude seat directly) is not visible to it. Live costs have not been measured: DEMO never calls Claude, and tests use a stand-in that reports a fixed cost.
