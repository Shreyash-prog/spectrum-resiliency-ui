# Exports: html, pptx, xlsx, pdf, docx

Anything the Insight Agent produces (a chart, several charts, a table, a whole dashboard) can be downloaded as a file in five formats.

## Calling it

`POST /api/v1/copilot/export/{format}` where format is `html`, `pptx`, `xlsx`, `pdf` or `docx`. `GET /api/v1/copilot/export/options` returns the formats, palettes (with swatches for both themes), limits and the request shape, for building a menu.

Body (JSON, at most 5 MB): `title`, `subtitle`, `chart` (one spec) or `charts` (list), `tables` (`{name, columns, rows, caption}`), `kpis` (`{label, value, delta, tone}`), `markdown` (`[[chart:N]]` places chart N), `queries` (`{query_id, purpose, sql, ...}`), `what_changed`, `palette` (id), `theme` (`light` or `dark`), `persist` (default `false`), `filename`.

Chart specs are the ones the agent already writes (`bar`, `horizontal_bar`, `stacked_bar`, `line`, `area`, `scatter`, `pie`, `doughnut`, `radar`, `mixed`, `heatmap`, `treemap`, `sunburst`, `sankey`, `funnel`, `gauge`, `histogram`, `boxplot`, `candlestick`). Each goes through the same validation, so an unknown kind is refused (422).

The response is the file, with `X-Export-Bytes` and `X-Export-Format`. With `persist: true` it is also registered for the Reports library (`X-Report-Id`, `X-Report-Url`) and purged after 2 days like every generated file.

## Storage

Nothing is written by default. Rendering is in memory; the PDF writer uses a temp folder that it removes in a `finally`. Images are quantised (PNG palette) where that is visually safe, native charts are used wherever the format has them, and metadata is stripped.

## Palettes

Nine, defined in `backend/daa/render/palettes.py`: Spectrum blue and orange (default: blue current, orange defect, grey baseline), Colour-blind safe, Teal and amber, Ocean, Forest, Sunset (warm), Slate and rust, High contrast, Greyscale for print (hatch patterns and different markers so nothing depends on colour). Each has categorical, sequential and diverging ramps for light and dark, plus status colours. `palettes.check()` (run by the tests) enforces: categories at 3:1 against the chart surface, neighbouring categories at a CIELAB distance of at least 22 (12 for the greyscale set, which also uses patterns), no violet or purple hue, a steady sequential ramp, status colours that carry white text at 4.5:1.

## The HTML file

One offline file: the chart library and this layer are inlined and a content-security policy blocks every remote load (`script-src` only with a per-file nonce). Light and dark mode follow the system until the reader chooses; the choice and the palette are remembered in `localStorage` when the browser allows it. Changing either redraws every chart, and the legend, table chips and tiles follow. Each chart has Download PNG, Download CSV, Data labels and View data. Tables sort, filter and have a Heat option that shades numbers with the palette's sequential ramp. Printing always uses the light page.

Model output and data are escaped before they reach the page; embedded JSON has `<`, `>` and `&` escaped.

## Not done

* Charts the PowerPoint format cannot draw natively (heat map, treemap, sunburst, Sankey, funnel, gauge, box plot, candlestick, mixed bar and line) are one quantised image; the Excel export shows those as data sheets (heat maps get a colour scale).
* Word and PDF draw charts with the existing chart renderer (headless Chromium when present, matplotlib otherwise); with five charts that takes 10 to 15 seconds.
* Dark theme applies to HTML and PowerPoint. Excel, Word and PDF are always light (they are for printing and sharing).
