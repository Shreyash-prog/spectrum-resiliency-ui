# Spectrum Resiliency One

Resiliency Studio 2.5.7 and the Data Analysis Agent 7.9.0, merged into one product: one URL, one sign-in, one environment selector, one Analyst, and a landing page (Horizon) that judges every data product against its agreed window.

```bash
bin/so demo
```

Then open http://127.0.0.1:8100/ and sign in as `editor@cox.com` / `admin@cox.com` / `viewer@cox.com` with `Spectrum!Demo2026` (DEMO personas on the sign-in page). Everything in DEMO mode is synthetic and labelled.

| Document | |
|---|---|
| [INSTALL_LINUX.md](INSTALL_LINUX.md) | install and run on Linux (start here) |
| [docs/EXPERIENCE_DESIGN.md](docs/EXPERIENCE_DESIGN.md) | v1.2 cinematic experience: research, design, performance, verification |
| [docs/spectrum-one-showcase.mp4](docs/spectrum-one-showcase.mp4) | one-take recording of the experience |
| [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) | five-minute leadership script |
| [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md) | roles, routes, journeys, feature inventory |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | modular monolith, trust boundaries, status semantics |
| [docs/MERGE_AUDIT.md](docs/MERGE_AUDIT.md) | source forensics and KEEP/MERGE/REPLACE/DEPRECATE matrix |
| [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md) | fixed issues, remaining risks, deployment controls |
| [docs/TEST_REPORT.md](docs/TEST_REPORT.md) | executed checks with evidence |
| [docs/TOOLING_DECISIONS.md](docs/TOOLING_DECISIONS.md) | libraries and skills evaluated, versions, licenses |
| [docs/DEPLOYMENT_RHEL.md](docs/DEPLOYMENT_RHEL.md) | RHEL install, systemd, nginx, health, rollback |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | changes and the pending list |
| [docs/screenshots/](docs/screenshots/) | 52 screenshots from the automated journey |

Layout: `backend/app` (Studio backend + new `resiliency`, `copilot`, `reports`, `platform` contexts; entrypoint `app.unified`), `backend/daa` (Data Analysis Agent engines as a package), `backend/daa_home` (DAA assets, SQL, scripts), `frontend` (React UI; new pages in `src/features/so`), `config/` (Studio YAML + `data_products.yaml`), `deploy/rhel`, `bin/so`.

Tests: `bin/so test` (backend, 905 tests) · `cd frontend && npx vitest run` · `cd frontend && PW_CHROMIUM=/opt/pw-browsers/chromium node e2e-so/journey.mjs` (against a running demo).
