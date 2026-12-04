# Tooling decisions

Method: inspected what was already installed and in both lockfiles first; for each candidate checked publisher, license, latest version/date from the npm/PyPI registry (`npm view …`, `pip show`, run 2026-11-05), fit with the existing stack, and bundle impact. Versions installed are pinned and at least two weeks old. No global or privileged installs; nothing paid; no external data transfer.

## Selected and used

| Tool | Version installed | License | Publisher / repo | Why | Verified |
|---|---|---|---|---|---|
| React Flow `@xyflow/react` | **12.3.6** (pinned; latest 12.12.1 published 2026-11-04 is too new to adopt) | MIT | xyflow (github.com/xyflow/xyflow) | Lineage & impact graph (pan/zoom/minimap/keyboard) | `npm ci`, build, rendered in Playwright; attribution kept |
| three.js `three` | **0.186.1** (published 2026-09-24; 0.187 is too new) | MIT | mrdoob (github.com/mrdoob/three.js) | The 3D signal sphere on Horizon and sign-in; lazy-loaded chunk (136 KB gz), only on those pages | build, WebGL render verified in Playwright (SwiftShader) |
| GSAP `gsap` | **3.15.0** (2026-04-13; 3.15.1 too new) | Standard "No Charge" license (free commercial use, Webflow; not OSI) | GreenSock / Webflow | Scene presets, sign-in timeline, ScrollTrigger; ordinary UI motion stays in the already-present framer-motion | build, journey checks of intro and presets |
| `@axe-core/playwright` | **4.10.1** | MPL-2.0 (dev only, not shipped) | Deque (github.com/dequelabs/axe-core-npm) | WCAG 2.2 AA scans inside the journey | 7 page scans in `e2e-so/journey.mjs`; issues found and fixed |
| Playwright (project-pinned 1.49.1) with the host's preinstalled Chromium | 1.49.1 | Apache-2.0 | Microsoft | E2E journey, screenshots, responsive & reduced-motion checks | 30/30 journey checks |
| Recharts (already in the Studio) | 2.15 | MIT | recharts | Evidence charts with baseline bands, annotations | Reused — no second chart library |
| `react-router-dom` | 6.28.0 → **6.30.6** | MIT | Remix | Patch-level upgrade for open-redirect advisories | Build + Vitest green |
| Python: FastAPI 0.162 / Starlette 1.10 / PyJWT 2.15 | see lock | MIT/BSD | | Required by DAA `mcp>=2`; Studio tests still pass (436) | `pip check` clean |
| DuckDB `>=1.1,<2` (1.5.6), pyarrow `<18` (17.0.0) | | MIT / Apache-2.0 | | DAA datasets + the demo warehouse; 2.x / pyarrow 18 break with numpy 1.26 | DAA tests 437 pass |
| sqlglot 25.24.5 (Studio pin) | | MIT | tobymao | Both guards + Oracle→DuckDB for the demo executor (with a small date-arithmetic rewrite) | unit tests |

## Skills used during the work

* **Anthropic `frontend-design` skill** (available in this environment as `anthropic-skills:frontend-design`): read in full before the UI work; drove the design plan (cool navy instead of cream/terracotta defaults, one signature element — the SLO flight board, AI hue reserved for AI surfaces, no all-caps eyebrows, sentence-case copy, restraint on motion).
* `anthropic-skills:web-design-guidelines`, `ui-ux-pro-max`, `webapp-testing` were available but not loaded: the frontend-design skill plus axe + Playwright covered the same ground; noted rather than claimed.
* Vercel `agent-skills`, `obra/superpowers`, `nextlevelbuilder/ui-ux-pro-max-skill`: **not installed**. Installing third-party skill repos into a corporate build is a supply-chain decision for your team; the workflow they encourage (plan → small verified steps → tests → review) was followed manually and is visible in the git history.

## Evaluated, not adopted (yet)

| Candidate | Registry facts (2026-11-05) | Decision |
|---|---|---|
| Apache ECharts | 6.1.0, Apache-2.0 | DAA already **vendors** ECharts for its renderers (kept). For the React UI, adding it next to Recharts would double the chart bundle; revisit if dense (10k+ point) charts are needed. |
| TanStack Table / Virtual | table 9.3.1, MIT | The Studio's `DataTable` covers current list sizes (≤ few hundred rows). Adopt when the products/incidents lists need virtualisation. |
| Radix UI | dialog 1.3.1, MIT | The Studio already has accessible Modal/Drawer/Popover primitives; axe found no issues with them. Not needed now. |
| Storybook | 10.6.5, MIT | Valuable for the design system, but a large dev dependency tree; proposed as a follow-up. |
| OpenTelemetry | `opentelemetry-api` 1.45.2 present transitively (Apache-2.0) | Correlation ids implemented now; exporter/collector wiring needs the corporate collector endpoint (pending). |
| OpenLineage | spec | Lineage API shaped to map 1:1; ingestion pending. |
| Grafana / OpenObserve / OpenMetadata / DataHub | | Reference architectures only, as requested — none installed. |

## Known dev-dependency advisories (not shipped to browsers)

`npm audit` lists advisories in `vite`, `vitest`, `@vitest/mocker`, `tinypool`, `esbuild`, `postcss`, `playwright` — all build/test-time tools that never run in production (the server serves prebuilt static files). Remaining runtime advisory: `react-router` < 7.18 (backslash open-redirect in `<Link>`/`useNavigate` with untrusted paths; SSR hydration issue not applicable to an SPA). Mitigated in code (`safeNext` on the only untrusted navigation, unit-tested); the 7.x major upgrade is in the pending list.
