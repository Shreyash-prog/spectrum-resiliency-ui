"""Generated files, chart validation and document text extraction (no database)."""
import io
import json

import pytest

from daa import documents, filegen
from conftest import make_config


@pytest.fixture
def cfg(tmp_path):
    return make_config(tmp_path)


def test_csv_from_table_json():
    data = filegen.render("csv", json.dumps({"columns": ["a", "b"], "rows": [[1, "x"], [2, None]]}), None)
    assert data.decode() == "a,b\r\n1,x\r\n2,\r\n"


def test_csv_passthrough_text():
    assert filegen.render("csv", "a,b\n1,2\n", None) == b"a,b\n1,2\n"


def test_xlsx_roundtrip(cfg):
    from openpyxl import load_workbook
    data = filegen.render("xlsx", {"sheets": [{"name": "Totals", "columns": ["Region", "Accounts"], "rows": [["East", 10], ["West", 12]]}]}, None)
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Totals"]
    assert [c.value for c in ws[1]] == ["Region", "Accounts"]
    assert ws["B3"].value == 12


def test_xlsx_rejects_plain_text():
    with pytest.raises(filegen.FileError):
        filegen.render("xlsx", "just text", None)


def test_pdf_with_table_and_headings():
    md = "# Summary\n\nAccounts grew 4%.\n\n- East up\n- West flat\n\n| Region | Accounts |\n|---|---|\n| East | 10 |\n| West | 12 |\n"
    data = filegen.render("pdf", md, "Weekly report")
    assert data[:4] == b"%PDF" and len(data) > 1000


def test_safe_names():
    assert filegen._safe_name("../../etc/passwd", "txt") == "passwd.txt"
    assert filegen._safe_name("report", "pdf") == "report.pdf"
    assert filegen._safe_name("data.CSV", "csv") == "data.CSV"


def test_chart_validation_bar():
    spec = filegen.validate_chart({"type": "bar", "title": "T", "labels": ["a", "b"], "series": [{"name": "s", "values": [1, "2"]}]})
    assert spec["series"][0]["values"] == [1.0, 2.0] and spec["labels"] == ["a", "b"]


def test_chart_validation_scatter_and_errors():
    spec = filegen.validate_chart(json.dumps({"type": "scatter", "series": [{"name": "p", "values": [[1, 2], {"x": 3, "y": 4}]}]}))
    assert spec["labels"] is None and spec["series"][0]["values"][1] == {"x": 3.0, "y": 4.0}
    with pytest.raises(filegen.FileError):
        filegen.validate_chart({"type": "bar", "series": [{"name": "s", "values": [1]}]})          # no labels
    with pytest.raises(filegen.FileError):
        filegen.validate_chart({"type": "pie3d", "labels": ["a"], "series": [{"values": [1]}]})
    with pytest.raises(filegen.FileError):
        filegen.validate_chart({"type": "line", "labels": ["a"], "series": [{"values": ["x"]}]})


def test_extract_text_formats(tmp_path):
    t = tmp_path / "a.txt"; t.write_text("hello\x00world")
    assert documents.extract_text(t, "txt", 1000) == ("helloworld", "READY")
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = "S1"; ws.append(["h1", "h2"]); ws.append([1, "z"])
    x = tmp_path / "b.xlsx"; wb.save(x)
    text, st = documents.extract_text(x, "xlsx", 1000)
    assert st == "READY" and "=== sheet S1 ===" in text and "1,z" in text
    import docx
    d = docx.Document(); d.add_paragraph("para one"); tbl = d.add_table(rows=1, cols=2); tbl.rows[0].cells[0].text = "c1"
    w = tmp_path / "c.docx"; d.save(w)
    text, st = documents.extract_text(w, "docx", 1000)
    assert st == "READY" and "para one" in text and "c1" in text
    pdf = tmp_path / "d.pdf"; pdf.write_bytes(filegen.render("pdf", "Some pdf text", "Title"))
    text, st = documents.extract_text(pdf, "pdf", 5000)
    assert st == "READY" and "Some pdf text" in text
    b = tmp_path / "e.bin"; b.write_bytes(b"\x00\x01")
    assert documents.extract_text(b, "bin", 10) == ("", "UNSUPPORTED")
    assert documents.extract_text(tmp_path / "f.txt", "txt", 10)[1] == "FAILED"


def test_extract_truncates(tmp_path):
    t = tmp_path / "big.txt"; t.write_text("x" * 500)
    text, _ = documents.extract_text(t, "txt", 100)
    assert text.startswith("x" * 100) and "truncated" in text


CHARTS = [{"type": "line", "title": "Gross MRC by quarter", "labels": ["24Q4", "25Q1", "25Q2"], "series": [{"name": "East", "values": [3.1, 3.3, 3.5]}, {"name": "West", "values": [3.0, 2.9, 3.4]}], "y_label": "$M"},
          {"type": "stacked_bar", "title": "Orders by region", "labels": ["24Q4", "25Q1"], "series": [{"name": "East", "values": [42, 40]}, {"name": "West", "values": [35, 33]}]},
          {"type": "pie", "title": "Share", "labels": ["East", "West"], "series": [{"name": "s", "values": [60, 40]}]},
          {"type": "horizontal_bar", "title": "Top tables", "labels": ["A", "B"], "series": [{"name": "rows", "values": [10, 5]}]}]


def test_chart_png_all_types():
    for c in CHARTS + [{"type": "scatter", "title": "s", "series": [{"name": "p", "values": [[1, 2], [2, 3]]}]},
                       {"type": "radar", "labels": ["a", "b", "c"], "series": [{"name": "r", "values": [1, 2, 3]}]},
                       {"type": "mixed", "labels": ["a", "b"], "series": [{"name": "bars", "values": [1, 2]}, {"name": "line", "values": [2, 1], "type": "line"}]}]:
        png = filegen.chart_png(filegen.validate_chart(c))
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000


def test_pdf_and_xlsx_with_charts(tmp_path):
    md = "# Summary\n\nSales up.\n\n[[chart:1]]\n\nMore text.\n"
    pdf = filegen.render("pdf", md, "Report", CHARTS)
    assert pdf[:4] == b"%PDF" and len(pdf) > 60000          # four embedded images
    (tmp_path / "r.pdf").write_bytes(pdf)
    from pypdf import PdfReader
    rd = PdfReader(str(tmp_path / "r.pdf"))
    assert sum(len(p.images) for p in rd.pages) == 4
    xlsx = filegen.render("xlsx", {"columns": ["a"], "rows": [[1]]}, None, json.dumps(CHARTS[:2]))
    import zipfile
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(xlsx))
    assert "Charts" in wb.sheetnames and "ChartData" in wb.sheetnames
    names = zipfile.ZipFile(io.BytesIO(xlsx)).namelist()
    assert len([n for n in names if n.startswith("xl/charts/chart")]) == 2      # native Excel charts, not pictures


def test_bad_chart_in_file_is_reported():
    with pytest.raises(filegen.FileError):
        filegen.render("pdf", "x", None, [{"type": "nope", "series": []}])
