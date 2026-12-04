# Prism spec against what Spectrum already has (Analyst / Insight Agent section)

Status as of 1.22.0. "Have" means it works today and is tested; "Partial" means a version exists; "Gap" means not built.
Nothing here has been run against a real Claude seat, real Oracle or real Jira from this build environment (demo data and a stand-in `claude` only).

## 1. Connections (spec §3)

| Spec | State | Notes |
|---|---|---|
| Per-person Claude token, encrypted, write-only | Have | Insight Agent → Claude; Fernet; per-person config dir; no server-wide key can outrank it |
| Claude API-key mode (Messages API, streaming, caching) | Gap | Only the subscription-token path (Claude Code headless) exists |
| Token check on demand, fingerprint, added date | Partial | Test on save and a status card; no expiry countdown, no top-bar dot |
| Context ring, compact at 80 % | Gap | Monthly budget meter exists (cost), not a context-window meter |
| Per-message usage hover (in/out/cached, duration, model, cost) | Partial | Engine badge + cost per answer; no token breakdown |
| Budgets per person, soft 80 % / hard 100 % | Have | `SO_CLAUDE_MONTHLY_BUDGET_USD`, per-person cap; org cap and admin usage view are gaps |
| Jira per-person token, test, read tools | Have | search, issue, extract, projects; read-only |
| Jira write tools with approval cards | Gap | Deliberately read-only today; needs an approval-card flow and your sign-off |
| Jira issue hover cards in chat | Gap | Keys link out only |
| MCP client with admin-registered servers, per-chat toggles | Gap | Internal MCP server only |

## 2. Chat experience (spec §4)

| Spec | State |
|---|---|
| Streaming text, live step timeline, SQL per step with rows/timing | Have |
| Plan shown before/while running | Partial (plan card while running; no plan-on-hover, no edit before run) |
| Fast / Deep / Auto mode | Gap (one profile; Claude budget caps exist) |
| Model picker from provider list | Gap (SO_CLAUDE_MODEL setting only) |
| Target (env x database) picker, divider on switch | Have (picker); divider gap |
| Attachments (PDF, DOCX, XLSX, CSV, images) with vision | Gap (DAA has document intake server-side; no chat attach UI) |
| Slash commands, @ mentions | Gap |
| Stop button, queue next message | Have (stop); queue gap |
| SQL edit, re-run, result diff, re-answer, remember fix | Gap (SQL shown read-only; DAA has feedback and memory server-side) |
| Regenerate, edit and resend, branches, thumbs, share link | Gap |
| Clarifier cards (ask_user) | Gap (DAA questions forced off; no answer panel) |
| Conversation search, pin, rename, folders/projects, export | Partial (search, history rail; the rest gaps) |
| Command palette | Partial (app-wide palette exists; analyst actions not in it) |

## 3. Rich outputs (spec §5)

| Spec | State |
|---|---|
| ECharts chart types (bar, line, doughnut, heatmap, sankey, gauge, treemap, more) | Have (DAA renderer) |
| Mermaid diagrams, sandboxed dashboards, dataset cards, file cards | Have |
| Per-visual hover toolbar (type switcher, export, pin, ask about this chart) | Gap |
| KPI row with deltas and sparklines | Partial (KPI tile with delta pill; sparkline gap) |
| Virtualized pivot table, waterfall, geo map, comparison card | Gap |
| Report canvas side panel with section editing; boards/dashboards | Partial (reports panel, PDF/Excel; canvas and boards gaps) |
| Visual critic | Partial (DAA critique checks figures against tool results) |

## 4. Quality, memory, skills (spec §6, §7)

| Spec | State |
|---|---|
| Answer-style prompt, writer critic | Partial (DAA method prompt and critique; no separate writer critic) |
| Memory (opt-in, viewable, deletable), "used memory" chip | Partial (memory exists; chip and editor gaps) |
| Skills with parameters and gallery | Partial (DAA skills server-side; no gallery UI, 10 starter skills gap) |
| Semantic catalog page, @table autocomplete | Gap |

## 5. Security, storage, tokens, deployment (spec §9 to §12)

| Spec | State |
|---|---|
| SELECT-only SQL guard, row caps, timeouts, audit | Have (sqlglot AST checks gap: current guard is regex/token based, hardening item) |
| Argon2 auth, roles, SSO | Partial (roles and sign-in exist; OIDC/SAML gap) |
| Housekeeping, retention, quotas, storage report | Partial (retention and rotation exist; per-person quota UI, watermark eviction, dedupe, `purge --dry-run` CLI gaps) |
| Token efficiency: prompt-cache ordering, result handles, tool pruning, model routing, CI token check | Partial (results stay server-side as datasets; cache ratio, routing and CI token gate not measured) |
| systemd, nginx, doctor, health | Have (`bin/so`, service unit, `bin/so doctor`); metrics endpoint gap |
| Load for 200 people | Have (measured, see INSTALL_LINUX.md Capacity) |

## What does not carry over as written

* **Standalone repo, Postgres app store, shadcn/Radix, Monaco, assistant-ui.** Inside Spectrum the app store is SQLite (WAL) with the DAA tables on it, the UI is the existing React/Tailwind system, charts are ECharts already. Adding Monaco (about 2 MB) and TanStack Table/Virtual is reasonable; a Postgres app store and a rewrite to shadcn are a different project.
* **Direct Anthropic API mode.** Possible, but each person would then pay per token on an API key instead of their seat; the server would also need outbound access to the API. Needs your call (cost, data transfer).
* **Jira writes and Atlassian MCP.** External writes and a remote service; each needs your explicit approval.

## Suggested order (inside Spectrum)

1. Composer and trust layer: Fast / Deep / Auto, model picker, context ring, per-message token hover, token expiry and top-bar status dot.
2. SQL correction loop: editor (Monaco), re-run, result diff, re-answer, remember fix.
3. Output toolbar on every visual, attachments with vision, clarifier cards, regenerate and branches.
4. Skills gallery, memory editor with "used memory" chip, @ mentions and slash commands, semantic catalog page.
5. Report canvas and boards.
6. Storage: per-person quota, watermark eviction, dedupe, purge CLI with dry run, admin storage view.
7. Token-efficiency measurements and CI gate (baseline first).

## Built since this analysis (1.23.0, milestone 1 of the suggested order)

Fast / Deep / Auto, model picker (configuration-driven, per-environment limits), context ring, token status dot with expiry estimate, per-answer token hover. Still open from the same milestone: compacting a conversation from the ring (it shows "nearly full" at 80 % and suggests a new chat), a context breakdown that uses the provider's token counter (today an estimate), and the org-level budget view.
