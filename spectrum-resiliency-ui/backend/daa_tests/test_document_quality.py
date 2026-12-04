"""Document quality harness as tests: every real analysis fixture (tests/fixtures/analyses/*.md) is turned into PDF, HTML, Word, Excel (the real build path, offline) and
PowerPoint (the export service), then checked mechanically: files open, every number and identifier is in the file, tables are real tables, no internal text leaks, PDF has no
empty pages / clipped text / unembedded fonts / orphan headings, HTML is self-contained with light/dark and a print stylesheet, Excel sheets have styled, frozen headers.
`python backend/tools/render_check.py` runs the same checks and also renders PNGs into docs/screenshots-final/documents for a person to look at."""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import render_check as rc  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("pdftotext"), reason="poppler is needed for the PDF checks")
FIXTURES = sorted(rc.FIXTURES.glob("*.md"))


@pytest.mark.parametrize("fixture", FIXTURES, ids=[f.stem for f in FIXTURES])
def test_every_format_holds_the_analysis_and_passes_the_mechanical_checks(fixture, tmp_path):
    r = rc.run(fixture, render=False)
    assert set(r["files"]) >= {"pdf", "html", "docx", "xlsx"}, r["files"]
    assert not r["problems"], "\n".join(r["problems"])
    assert not any("FIDELITY" in w for w in r["warnings"]), r["warnings"]


def test_status_labels_are_badges_with_a_word_in_every_format(tmp_path):
    text = (rc.FIXTURES / "surcharge_rca.md").read_text(encoding="utf-8")
    with rc.Harness(tmp_path) as h:
        files = h.build(text, ("pdf", "html", "docx"))
    assert "VERIFIED" in rc.pdf_text(files["pdf"]) and "INFERRED" in rc.pdf_text(files["pdf"]) and "OPEN" in rc.pdf_text(files["pdf"])
    html = files["html"].read_text(encoding="utf-8")
    assert 'class="badge b-verified"' in html and 'class="badge b-inferred"' in html and "{verified" not in html.lower()
    assert "VERIFIED" in rc.docx_text(files["docx"])
    # no violet / purple in the badge colours or the report palette defaults
    assert not any(c in html.lower() for c in ("#7c3aed", "#8b5cf6", "#6d28d9", "violet"))


def test_the_reading_frame_comes_first_and_what_could_not_be_verified_is_prominent(tmp_path):
    text = (rc.FIXTURES / "surcharge_rca.md").read_text(encoding="utf-8")
    with rc.Harness(tmp_path) as h:
        h.build(text, ("html",))
        titles = [s["title"] for s in h.outline["sections"]]
    assert titles[0] == "Executive summary" and titles[1] == "What we could not verify"
    assert titles[-1] in ("Queries", "Appendix: queries behind this report") or "Queries" in titles


def test_self_notes_and_detail_binding():
    from app.daa_bridge.routing import drop_self_notes
    from daa import answer_doc
    assert drop_self_notes("Done.\nRewrite s2 without mermaid text and add the diagram properly.\nFindings follow.") == "Done.\nFindings follow."
    assert drop_self_notes("Add a monthly check that alerts on a drop of more than 20%.") == "Add a monthly check that alerts on a drop of more than 20%."
    assert answer_doc.detail_wanted("/detailed create a PDF of this analysis") == "full"
    assert answer_doc.detail_wanted("/summary create a PDF of this analysis") == "summary"
    assert answer_doc.detail_wanted("give me a one page brief") == "summary"
