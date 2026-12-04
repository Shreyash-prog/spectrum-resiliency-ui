# Generate with AI in the Configurator, and one AI engine for every AI feature (1.31.28)

## 1. One engine for every AI feature

The Insight Agent already let each person choose Claude or Kiro. From 1.31.28 the same choice runs every other AI feature.

| Feature | Before | Now |
| --- | --- | --- |
| Data reliability tests (Verity loop: planner, author, critic) | Claude only | the person's engine |
| S2TM requirement review, missing-logic drafts, test builder (workbook) | Claude only | the person's engine |
| The side chat on the Studio pages (behind its flag) | Claude only | the person's engine |
| Repair pass for a structured reply that is not valid JSON (S2TM, reliability) | Claude only | the person's engine |
| Configurator: Generate with AI (new) | - | the person's engine |

Not moved: the Data Analysis Agent engine behind the Insight Agent (`app/daa_bridge`, `daa.claude_runner`). It is part of the chat, needs tools and Claude sessions, and the chat already routes to Kiro through its own provider. The token check in the Insight Agent's Claude card stays Claude by definition.

### The module: `backend/app/ai/engine.py`

```
current(email)                      -> "claude" | "kiro"      (kiro_cli.engine_for: own choice, else SO_INSIGHT_ENGINE; SO_INSIGHT_ENGINE_LOCK=1 pins it)
status(email)                       -> {engine, label, ok, reason, connected, installed, locked, connect: {text, href}, engines}
complete(email, prompt, *, system=None, tools=None, timeout=600, purpose="", env="", typed=None, reason="")
                                    -> {text, usage, engine, engine_label, model, ms, cost_usd}
stream(email, prompt, cancelled, ...) -> {"type":"text","delta"} ... {"type":"done", ...} | {"type":"error", text, code, engine, connect?}
public(result, user)                -> the result without dollars for a non-administrator
```

* Claude runs through `claude_direct.complete`: the command line is the one already used (`claude -p --output-format json --tools "" --strict-mcp-config --mcp-config {...} --max-turns 1 --no-session-persistence --model ...`), prompt on stdin. The only addition is the fixed security section in `--append-system-prompt` (after the feature's own system text).
* Kiro runs through `kiro_cli.stream_chat` without tools: `kiro-cli chat --no-interactive --trust-tools= <prompt>`, the existing text-only mode. The run gets a folder of its own in the person's private Kiro space, removed afterwards, so nothing is resumed. The sign-in is checked first (`whoami`). Kiro takes the prompt as one command-line argument: a request over about 100 KB is refused with a plain message (narrow it or switch to Claude). `tools` is not supported here; work that needs tools belongs to the Insight Agent.
* Guardrails, same as the chat: what the person typed (`typed`) goes through `chat_guard.screen_question` (a request for credentials is refused before any engine starts); credential-shaped values are removed from the prompt (`security/redact`) and from the answer; removals are audited by type. A JSON reply stays JSON after a redaction.
* Usage: one `so_llm_usage` row per call with the engine and a route `<engine>:<purpose>` (`claude:planner`, `kiro:s2tm`, `kiro:config-generate`). Claude calls are reserved against and recorded in the person's monthly allowance as before (402 when it is used up). Kiro rows carry cost 0. A non-administrator never receives a dollar field.
* Not connected: `EngineError(code="connect_required", engine, connect={engine, label, text: "Connect Kiro", href: "/intelligence/analyst"})`.

### Endpoints

* `GET /api/v1/ai/claude/status` and `POST /api/v1/ai/claude/ask` keep their paths; they now answer for the person's engine and return `engine`, `engine_label`, `connect`.
* `GET /api/v1/ai/engine`, `PUT /api/v1/ai/engine {engine}`: the same choice as `/copilot/engine`, open to everyone signed in (the Insight Agent's endpoint needs the analysis capability).

### UI

Every AI page shows one line: **AI engine**, the Claude | Kiro switch, whether the chosen engine is connected, and a link to connect it (`AiEngineInline` in `frontend/src/features/so/aiEngine.tsx`). The header status, the notice, the drawer and every gate say "Connect Claude" or "Connect Kiro" according to the choice, and the wording on the pages follows the engine. The switch is disabled when an administrator locked the engine.

## 2. Configurator: Generate with AI

Page: **Configurator > Generate with AI** (`/studio/ai-generate`), also reached from "Generate with AI" on a new config and "Generate statements with AI" in the SQL studio.

### What the person does

1. **Samples.** Choose up to 10 existing configs of the current environment (searchable picker: mapping, job, framework, load type). For new configs they may also paste samples (one config as JSON, several as a JSON list, rows with `config_json`, or any text) and upload sample files.
2. **Requirements.** Free text: table, load type, schedule, columns, what to change or delete.
3. **Several configs in one request.** One target per line (a list or a pasted table: the name first, then its details). One draft per target, up to 25 per request, generated 4 at a time.
4. **What will be sent.** Every sample by name with its size, how many credential keys were removed and values redacted, and for a sample that does not fit the prompt budget, that it is left out and why. No sample is dropped silently.
5. **Generate.** With many targets the page sends a few per request, shows "Request 2 of 4", and keeps what was generated if a later request fails.

### New configs

* The model returns `{configs: [{name, config, identity?, notes, assumptions, unsure}], notes}`.
* The server reads the reply defensively (code fences, text around it, trailing commas), then for each config separately: deprecated aliases are migrated (`config_normalize`), unknown keys are dropped and reported, credential keys are dropped, an S3 path or bucket that is not this environment's default and that nobody supplied is removed, GPG keyring and recipient that are not this environment's are removed, required keys the form cannot fill are reported, `config_lint` runs. One bad config never loses the good ones.
* **Nothing is saved.** The page turns each draft into a form value exactly as the form builds a new config: the registry's defaults, the generated values over them, then the form's own derivations (row names, source and error table, S3 paths of the selected environment, GPG settings, log folders). The checks shown are the form's own (`POST /studio/lint`).
* Review list: name, check status, number of unsure fields, number of fields set by the AI, dropped keys. Each draft: Details, Open in the form, Full editor, Accept, Discard.
* In the form, a field the AI filled carries an **AI** mark until the person changes it; a field the model was unsure about is highlighted and marked **AI unsure**. The full editor adds a banner with Regenerate and Discard.
* **Save all valid** saves only drafts that pass their checks, one at a time through the normal save (`POST /studio/configs/bulk`, `op: create`: the role check, the lint gate and the audit row of the form), and shows a result for every draft. A name that already exists is flagged and never overwritten (the save itself also refuses it).

### UPDATE and DELETE statements

* The selected configs are the rows to change. The model returns `{statements: [{sql, target, why}], notes, assumptions}`.
* A statement passes only when it is one statement of the requested kind, against the config table the repository uses for that connection (`CHARTER.INFA_PROCESS_METADATA_CFG` by default), with one WHERE that names at least one key column (`WORKFLOW_NM`, `MAPPING_NM`, `JOB_NM`) with literal values that belong to the selected configs, and no OR, sub-query, DDL, MERGE, INSERT, PL/SQL, COMMIT or database link. A DELETE without a key-based WHERE is refused. Refused statements are listed with the reason and left out of the script.
* Row count: a `SELECT COUNT(*)` with the same WHERE runs through the read-only guard on the metadata connection (the demo store in DEMO mode). When it cannot run, the row says so.
* **Nothing is executed.** The statements appear in an editable script to copy or download, the same hand-over as the SQL studio. The script has no live COMMIT.

### Server

`backend/app/services/config_ai.py` (pure: contract, samples, prompts, parsing, validation) and `backend/app/routers/config_ai.py`:

* `GET /api/v1/studio/ai/options`: engine, limits.
* `POST /api/v1/studio/ai/preview`: what would be sent. No model call.
* `POST /api/v1/studio/ai/generate`: `{kind: config|update|delete, framework, samples[], pasted[], instructions, targets_text | targets[], several, examples, connection}`.

The prompt holds the field registry contract for the framework and environment (allowed keys, types, required, choices, defaults, which keys the form fills by itself). Deprecated aliases, credential keys and the GPG recipient value are not in it. Samples go through `config_normalize`, lose credential keys, and are redacted with `security/redact`.

Every generation writes one audit row (`so_audit`, category `config_ai`): who, engine, environment, sample names, counts. No content. Rate limit: 20 requests per person per 10 minutes (`config_ai.user`). Usage is recorded by the engine.

Settings: `SO_CONFIG_AI_MAX_SAMPLES` (10), `SO_CONFIG_AI_MAX_TARGETS` (25), `SO_CONFIG_AI_BATCH` (4), `SO_CONFIG_AI_PROMPT_CHARS` (300000, Claude), `SO_CONFIG_AI_PROMPT_CHARS_KIRO` (80000).

DEMO mode has no model: a stand-in builds drafts from the first sample of the chosen framework and says so in its notes.

### Tests

`backend/tests/test_ai_engine.py`, `backend/tests/test_config_ai.py` (synthetic stand-ins for both CLIs in `backend/tests/_ai_fakes.py`), `frontend/src/features/configs/aiGenerate.test.ts`, `frontend/src/features/so/aiEngineInline.test.tsx`.

### Not verified here

No real Claude, Kiro or Oracle was available. The Kiro text-only command is the one the chat already uses; how well a real model follows the contract, real prompt sizes against Kiro's argument limit, and the row count on a real Oracle connection need a check on the server.

## How a draft is built (1.31.38)

A draft is put together in four steps. Only the third uses a model.

1. **Facts from the requirements.** The table (`SCHEMA.TABLE`), history or incremental, active or not. Read by rule, no model.
2. **Assembly from the stored configs** (`backend/app/services/config_inventory.py`). The metadata table of the chosen connection is read (read-only). Each config is flattened to key paths and the table's own name inside a value becomes `{TABLE}` / `{table}`, so `ERR_ACCOUNT` and `ERR_LABOR` count as one pattern. Per kind (`eh:inc`, `eh:hist`, `s3:table_to_s3:inc`, ...) a key takes:
   - the value at least 90% of that kind use, unless the table's other config departs from its own kind's habit (then the table's value);
   - else the value of another config for the same table;
   - else a majority value (60%), marked "likely";
   - else it stays open.
   The load window is never copied. Credential keys and retired keys are never counted. Nothing is written to disk.
3. **The model** receives the registry contract, the catalog columns and primary key, what the framework code accepts, the assembled starting draft and the open keys. It is told to keep every value unless the requirements ask otherwise.
4. **Checks.** Keys the model left out are filled from step 2. Nothing the model wrote is overwritten; differences from the existing configs are listed. The registry validator and the linter run as before, and a value the framework code refuses is flagged.

### Confidence

Each key counts by where its value comes from: requirements or a 90% convention 1.0, same table 0.9, majority 0.7, written by the model 0.5, differs from the convention 0.4, marked unsure 0.2. The score is the average, shown per draft with the keys behind it. High is 90 and above, medium 75 to 89. It says how far existing configs back the draft. A key every config agrees on can still be wrong for a new table, so the score never replaces the review.

### Measured accuracy

`GET /api/v1/studio/ai/inventory?framework=eh&measure=true` (button: "Measure accuracy on existing configs") rebuilds every stored config from the others, given only its table and load window, and compares key by key. It reports the share identical, wrong values and open keys separately, the keys missed most, and table keys (DQ SQL, select list, watermark, partition key) on their own line, because those can only come from another config for the same table or from the model.

### Framework code

Admins upload `eh_framework.py` or the ORA2S3 file under Field registry, Scan. The file is stored as text in `<state>/framework_code/`, parsed with Python's syntax tree and never imported or run. An upload is refused when it does not parse or when a line looks like a credential. Upload again whenever the framework changes; the newest upload is used by scans and drafts.

### What it does not do

- Several targets in one request are not assembled this way yet; one config at a time is.
- A brand-new table with no other config gets its DQ SQL from the model, written against the catalog columns and primary key. Review it.
- No vector database or LangChain is used. Retrieval is exact: by framework, kind and table.
