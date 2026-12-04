"""v6.1: the Apple-design UI — sprite, shell, dialogs, chart theme and the shared palette."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "daa_home" / "static"


def test_index_shell_and_icons():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    sprite = (STATIC / "vendor" / "icons.svg").read_text(encoding="utf-8")
    have = set(re.findall(r'id="(i-[a-z0-9-]+)"', sprite))
    used = set(re.findall(r'href="#(i-[a-z0-9-]+)"', html))
    assert used and used <= have, used - have
    # the UI foundation loads before the app, and the app's ids are all present
    assert html.index("/static/ui.js") < html.index("/static/app.js")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'\$\("#([a-zA-Z0-9_-]+)"', js))
    present = set(re.findall(r'id="([^"]+)"', html))
    assert ids - present == {"net-canvas"} or not (ids - present), ids - present
    # the shell: one tinted action per view, title-case labels, an activity disclosure, no network canvas
    assert 'class="auth-card"' in html and "net-canvas" not in html
    assert '<details class="activity empty">' in html and '<ol class="steps"' in html
    assert ">New Chat<" in html and ">Claude Account<" in html and ">Sign Out<" in html and ">Admin Console<" in html
    assert 'content="light dark"' in html                         # follows the system appearance
    assert "claude setup-token" in html and "Data Analysis Agent" in html


def test_app_uses_hig_dialogs_not_browser_ones():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    body = js.split("const UI = window.DAA_UI", 1)[1]
    stripped = body.replace("UI.alert(", "").replace("UI.confirm(", "").replace("UI.prompt(", "").replace("window.alert(", "").replace("window.confirm(", "").replace("window.prompt(", "")
    assert not re.search(r"(?<![\w.])(alert|confirm|prompt)\(", stripped)
    ui = (STATIC / "ui.js").read_text(encoding="utf-8")
    for piece in ("UI.confirm", "UI.prompt", "UI.progress", "UI.activity", "aria-sort", "prefers-color-scheme", "daaChartTheme", "window.DAA_UI = UI"):
        assert piece in ui, piece
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    for piece in ("@media (prefers-color-scheme: dark)", "@media (prefers-reduced-motion: reduce)", "@media (prefers-contrast: more)", "backdrop-filter", ".alert .btn.primary.destructive", "--t-large-title: 26px"):
        assert piece in css, piece


def test_shared_palette_everywhere():
    from daa import filegen
    from daa.render import xlsx_native
    js = (STATIC / "echarts-spec.js").read_text(encoding="utf-8")
    pal = json.loads(re.search(r"var PALETTE = (\[[^\]]+\]);", js).group(1))
    assert pal == filegen.PALETTE == xlsx_native.COLORS and pal[0] == "#0076BC" and len(pal) == 12
    d3 = (STATIC / "visual-templates.js").read_text(encoding="utf-8")
    assert "'#0076BC', '#E8730C', '#2E9E5B'" in d3


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_echarts_follows_app_theme_and_user_wins():
    js = STATIC / "echarts-spec.js"
    script = f"""
const src = require('fs').readFileSync({json.dumps(str(js))}, 'utf8'); const w = {{}}; new Function('window', src)(w);
const plain = w.daaChartOption({{type: 'bar', title: 'Headline', subtitle: 'sub', labels: ['a','b'], series: [{{name: 's', values: [1,2]}}]}});
w.daaChartTheme = 'dark';
const auto = w.daaChartOption({{type: 'line', labels: ['a','b','c'], series: [{{name: 's', values: [1,2,3]}}]}});
const light = w.daaChartOption({{type: 'line', labels: ['a','b'], series: [{{name: 's', values: [1,2]}}], style: ['light']}});
const own = w.daaChartOption({{type: 'bar', labels: ['a'], series: [{{name: 's', values: [1]}}, {{name: 'q', values: [2]}}], colors: ['#123456'], series_style: [{{name: 'q', y_axis: 2}}]}});
w.daaChartTheme = 'light';
const back = w.daaChartOption({{type: 'bar', labels: ['a'], series: [{{name: 's', values: [1]}}]}});
console.log(JSON.stringify({{pos: plain.yAxis.position, split: plain.yAxis.splitNumber, sub: plain.title.subtext, flat: plain.series[0].itemStyle.color,
  autoColor: auto.color[0], autoInk: auto.textStyle.color, autoBg: auto.backgroundColor === undefined, lastLabel: auto.series[0].data[2].label.show,
  lightColor: light.color[0], lightBg: light.backgroundColor, ownColor: own.color[0], axes: own.yAxis.map(a => a.position), backColor: back.color[0], backInk: back.textStyle.color}}));
"""
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out["pos"] == "right" and out["split"] == 4 and out["sub"] == "sub" and out["flat"] == "#0076BC"
    assert out["autoColor"] == "#2E9BE6" and out["autoInk"] == "#F5F5F7" and out["autoBg"] and out["lastLabel"] is True
    assert out["lightColor"] == "#0076BC" and out["lightBg"] == "#FFFFFF"            # "light" in the request beats the app's dark appearance
    assert out["ownColor"] == "#123456" and out["axes"] == ["right", "left"]          # the person's colours win; a second axis takes the other edge
    assert out["backColor"] == "#0076BC" and out["backInk"] == "#1D1D1F"


def test_flow_panel_mirrors_the_orchestrator_tool_families():
    """v6.2: the "How it works" panel maps every MCP tool to a chip; the map must stay in step with orchestrator.PHASE_OF."""
    from daa import orchestrator
    js = (STATIC / "flow.js").read_text(encoding="utf-8")
    block = js.split("const TOOL_NODE = {}", 1)[1].split("const VERB =", 1)[0]
    names = set()
    for m in re.finditer(r'map\("([a-z]+)", \[([^\]]*)\]', block):
        names |= set(re.findall(r'"([a-z_]+)"', m.group(2)))
    assert names == set(orchestrator.PHASE_OF), (names ^ set(orchestrator.PHASE_OF))
    # every node icon exists in the sprite; every tool node named in the map is a node
    sprite = (STATIC / "vendor" / "icons.svg").read_text(encoding="utf-8")
    have = set(re.findall(r'id="i-([a-z0-9-]+)"', sprite))
    nodes_block = js.split("const NODES = [", 1)[1].split("];", 1)[0]
    node_ids, icons = set(), set()
    for m in re.finditer(r'\["([a-z]+)", \d+, \d+, "([a-z0-9-]+)"', nodes_block):
        node_ids.add(m.group(1)); icons.add(m.group(2))
    assert icons <= have, icons - have
    assert set(re.findall(r'map\("([a-z]+)"', block)) <= node_ids
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-flow"' in html and "/static/flow.js" in html and html.index("/static/flow.js") < html.index("/static/app.js")
    assert 'id="help-flow"' in html
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    for hook in ("FLOW.start({ question, target", "FLOW.start({ resumed: true })", "FLOW.event(ev)", "FLOW.end(", "FLOW.reset()"):
        assert hook in app, hook
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert ".flow {" in css and "position: absolute" in css.split(".flow {", 1)[1][:80]      # floats; takes no layout space


def test_office_package_under_zip_name_and_many_document_ids(tmp_path):
    """v6.3.1: a .docx uploaded as 'x.zip' is one document (not forty XML members); /api/ask accepts a zip's many ids."""
    import io
    import zipfile
    from daa import docmodel, models
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("word/document.xml", "<w:document/>"); z.writestr("word/media/image1.png", b"\x89PNG")
    assert docmodel.ooxml_kind(buf.getvalue()) == "docx"
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("xl/workbook.xml", "<workbook/>")
    assert docmodel.ooxml_kind(buf2.getvalue()) == "xlsx"
    buf3 = io.BytesIO()
    with zipfile.ZipFile(buf3, "w") as z:
        z.writestr("Blueprint.docx", b"PK"); z.writestr("DDL.sql", "CREATE TABLE t (a NUMBER)")
    assert docmodel.ooxml_kind(buf3.getvalue()) is None                     # a real project zip is expanded as before
    assert docmodel.ooxml_kind(b"not a zip") is None
    req = models.AskRequest(conversation_id=1, question="q", document_ids=list(range(1, 41)))
    assert len(req.document_ids) == 40


def _streamed_zip(members, truncate_in_last=False, drop_central=False):
    """A zip written like a server streams a folder download: data descriptors, central directory last."""
    import io
    import zipfile

    class Unseekable(io.RawIOBase):
        def __init__(self): self.buf = io.BytesIO()
        def writable(self): return True
        def write(self, b): return self.buf.write(b)
        def seekable(self): return False

    w = Unseekable()
    with zipfile.ZipFile(w, "w") as z:
        for name, body, comp in members:
            z.writestr(name, body, compress_type=comp)
    data = w.buf.getvalue()
    if drop_central:                       # cut at the start of the OUTER central directory (its offset is in the EOCD record)
        import struct
        eocd = data.rfind(b"PK\x05\x06")
        data = data[:struct.unpack("<I", data[eocd + 16:eocd + 20])[0]]
    if truncate_in_last:
        data = data[:data.rfind(b"PK\x03\x04") + 60]
    return data


def test_streamed_and_truncated_zip_downloads_are_recovered():
    """v6.3.2: a SharePoint-style streamed zip cut off before its central directory used to open as the internals of
    the last Office member; the local-header walk recovers every complete member and says the archive is incomplete."""
    import io
    import zipfile
    from daa import docmodel
    docx = io.BytesIO()
    with zipfile.ZipFile(docx, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("word/document.xml", "<w:document/>" * 50)
    docx_bytes = docx.getvalue()
    members = [("f/diagram.jpg", b"\xff\xd8\xff" + bytes(5000), zipfile.ZIP_STORED), ("f/blueprint.docx", docx_bytes, zipfile.ZIP_STORED),
               ("f/ddl.sql", b"CREATE TABLE t (a NUMBER);\n" * 40, zipfile.ZIP_DEFLATED), ("f/mapping.xlsx", b"PK" + bytes(300), zipfile.ZIP_STORED)]
    whole = _streamed_zip(members)
    files, notes = docmodel.expand_zip(whole)
    assert [n for n, _ in files] == [m[0] for m in members] and not notes          # complete: zipfile's view is used
    cut = _streamed_zip(members, drop_central=True)
    assert zipfile.ZipFile(io.BytesIO(cut)).namelist()[0] == "[Content_Types].xml"   # what the old code saw
    assert docmodel._central_matches_locals(cut) is False
    files, notes = docmodel.expand_zip(cut)
    assert [n for n, _ in files] == [m[0] for m in members]
    assert dict(files)["f/blueprint.docx"] == docx_bytes and dict(files)["f/ddl.sql"] == members[2][1]
    assert notes and "INCOMPLETE ARCHIVE" in notes[0] and "4 complete" in notes[0]
    torn = _streamed_zip(members, truncate_in_last=True)
    files, notes = docmodel.expand_zip(torn)
    assert [n for n, _ in files] == [m[0] for m in members[:3]]
    assert any("cut off" in n and "mapping.xlsx" in n for n in notes) and "INCOMPLETE ARCHIVE" in notes[0]
