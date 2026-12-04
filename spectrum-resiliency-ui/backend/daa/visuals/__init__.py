"""
Visual Studio (v5.8): planning engine, communicator and frontend engine for single charts / visuals requested in the
chat (not dashboards).

  planner   reads the request and the dataset, names the visual that answers it, and decides the ROUTE:
              native   -> render_chart (ECharts spec; prints in reports, cheapest)
              scripted -> a D3 template from static/visual-templates.js (waterfall, bullet, calendar heatmap, bump, slope,
                          dumbbell, lollipop, small multiples, network, chord, gantt, radial bar, beeswarm, streamgraph,
                          violin, ridgeline ...) when the native types cannot express it
              custom   -> free HTML/JS written by Claude against the data contract (window.__DAA_DATA__) when neither can
            and asks a question only when the request leaves a real choice open (which measure, which of two readings)
  spec      the versioned visual (what it shows, how) and the feedback-loop ops ("make it horizontal", "swap the measure",
            "use the colours of the logo", "larger fonts", "go back to version 1")
  handoff   data preparation from the dataset to the template's contract (aggregation, caps, type checks), theme
            resolution (palette from images), validation, and the Chromium QA pass (console errors, drawn output)
  frontend  renders: native chart event for the chat, or a self-contained HTML page (D3 / ECharts inlined, offline,
            sandboxed) shown in the chat like render_html_visual, plus PNG snapshots for documents
"""
