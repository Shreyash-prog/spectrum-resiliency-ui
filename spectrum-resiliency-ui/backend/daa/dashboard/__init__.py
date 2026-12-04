"""
Autonomous Dashboard Generator (v5.6).

Three parts, one contract:
  planner.py   the vision engine: reads the request + the data at hand (datasets, catalog), proposes KPIs, panels,
               filters, layout and theme, and generates the multiple-choice questions a dashboard needs answered
               (data, design, layout, interactivity) before anything is built; turns answers into a plan.
  spec.py      the contract between the two engines: the dashboard model, normalisation/validation, patch operations
               (the feedback loop), versions and storage.
  handoff.py   the communicator: resolves every panel/KPI/filter of a plan against the datasets (DuckDB), builds the
               data cubes the page needs, validates chart specs with the same validator the chat uses, and returns a
               build manifest plus a list of issues (errors block the build, warnings go back to the planner).
  frontend.py  the look-and-feel engine: manifest -> one self-contained HTML page (ECharts + D3 + the dashboard
               runtime), themes, layouts, KPI tiles, global filters, cross-filtering, drill tables, export, print.
"""
