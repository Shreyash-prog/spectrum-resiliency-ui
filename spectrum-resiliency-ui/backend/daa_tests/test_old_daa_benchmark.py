"""Golden test against the OLD DAA report (tests/fixtures/analyses/old_daa_mobile_sales_by_quarter.md): the document made from an answer must read like it --
a contents list with page numbers, numbered sections, 'Figure N.' captions that are action titles, real right-aligned tables with a bold Total row, the SQL in a code
block, an Assumptions section, charts suggested from the comparison tables, and every number of the answer present in every format."""
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import render_check as rc  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("pdftotext"), reason="poppler is needed for the PDF checks")
FIXTURE = rc.FIXTURES / "old_daa_mobile_sales_by_quarter.md"


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    with rc.Harness(tmp_path_factory.mktemp("bench")) as h:
        yield h.build(FIXTURE.read_text(encoding="utf-8"), ("pdf", "html", "docx", "xlsx"))


def test_pdf_has_contents_with_page_numbers_and_sections(files):
    import subprocess
    pages = subprocess.run(["pdftotext", "-layout", str(files["pdf"]), "-"], capture_output=True, text=True, check=True).stdout
    first = pages.split("\f")[0]
    assert "Contents" in first
    for title in ("Executive summary", "Quarterly mobile performance", "Assumptions and limitations"):
        assert re.search(re.escape(title) + r"[\s.\u2060]+\d+\s*$", first, re.M), title      # a dotted leader and a page number
    assert pages.count("Executive summary") == 2                                          # the contents line and the section: never two sections
    assert "**" not in pages


def test_figure_captions_are_action_titles_and_charts_were_suggested(files):
    pdf = rc.pdf_text(files["pdf"])
    assert re.search(r"Mobile lines sold \+46% QoQ \(22,506 .{1,3} 32,855\): growth comes from existing customers", pdf)
    assert "Figure 2. Mobile and Video doubled" in pdf
    html = files["html"].read_text(encoding="utf-8")
    assert html.count('"series"') >= 3, "three charts are suggested from the comparison tables"


def test_tables_are_real_and_the_total_row_is_bold(files):
    html = files["html"].read_text(encoding="utf-8")
    assert '<tr class="tot">' in html or "tr.tot" in html and "Total" in html
    import openpyxl
    wb = openpyxl.load_workbook(str(files["xlsx"]))
    seen = False
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            if row and str(row[0].value or "").strip() == "Total":
                seen = True
                assert row[0].font.bold, ws.title
                assert isinstance(row[1].value, (int, float)), "numbers are stored as numbers, not text"
    assert seen
    docx = rc.docx_text(files["docx"])
    assert "Total" in docx and "**" not in docx


def test_docx_contents_are_real_entries_with_page_fields(files):
    import zipfile
    xml = zipfile.ZipFile(files["docx"]).read("word/document.xml").decode("utf-8")
    assert xml.count("PAGEREF _Toc") >= 8 and "w:anchor=\"_Toc" in xml
    assert "Right-click" not in xml


def test_sql_and_assumptions_survive_in_every_format(files):
    for fmt in ("pdf", "html", "docx"):
        t = rc.READERS[fmt](files[fmt])
        assert "SELECT" in t and "SALES_PERFORMANCE" in t, fmt
        assert "Assumptions and limitations" in t, fmt


def test_chart_palettes_have_no_violet_and_no_black():
    js = (Path(__file__).resolve().parents[1] / "daa_home" / "static" / "echarts-spec.js").read_text(encoding="utf-8")
    import colorsys
    for hexv in set(re.findall(r'"#([0-9A-Fa-f]{6})"', js)):
        r, g, b = (int(hexv[i:i + 2], 16) / 255 for i in (0, 2, 4))
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        assert not (250 <= h * 360 <= 315 and s >= 0.25 and v >= 0.35), "violet/indigo colour #" + hexv
    palette_lines = [ln for ln in js.splitlines() if re.match(r"\s*var (PALETTE|PALETTE_DARK|VIVID|CVD|MONO) =", ln)]
    assert palette_lines and not any('"#000000"' in ln for ln in palette_lines)


def test_autochart_picks_comparable_columns_and_skips_mixed_measures():
    from daa import autochart
    seg = autochart.chart_from_table(["Segment", "2026-Q2", "2026-Q3"], [["Unlimited", "8,524", "23,901"], ["Gig", "5,578", "238"], ["Total", "14,102", "24,139"]],
                                     "Mobile lines +46% QoQ: growth comes from existing customers")
    assert seg and seg["type"] == "stacked_bar" and len(seg["series"]) == 2            # the Total row is not a segment
    assert autochart.chart_from_table(["Measure", "2026-Q2", "2026-Q3"], [["Lines", "22,506", "32,855"], ["Cancel rate", "1.3%", "1.3%"]], "x") is None
    assert autochart.humanize("q2_psu_per_day") == "Q2 PSU per day"
