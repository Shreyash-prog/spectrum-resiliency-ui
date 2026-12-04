"""Builds small requirement documents (Excel, Word, PDF) with known problems, for tests."""
import io
import zipfile

ROWS = [
    ["Target Schema", "Target Table", "Target Column", "Target Data Type", "Source Schema", "Source Table", "Source Column", "Source Data Type", "Transformation", "Logic SQL", "Nullable", "Key", "Default"],
    ["CHARTER", "CUST_DIM", "CUST_KEY", "NUMBER(12)", "STG", "CUST_SRC", "CUST_ID", "NUMBER(12)", "Direct move", "", "N", "Y", ""],
    ["CHARTER", "CUST_DIM", "CUST_NM", "VARCHAR2(20)", "STG", "CUST_SRC", "CUSTOMER_NAME", "VARCHAR2(50)", "Direct move", "", "Y", "", ""],
    ["CHARTER", "CUST_DIM", "STATUS_CD", "VARCHAR2(1)", "STG", "CUST_SRC", "STATUS", "VARCHAR2(10)", "Map Active to A, Inactive to I, etc", "", "N", "", ""],
    ["CHARTER", "CUST_DIM", "OPEN_DT", "DATE", "STG", "CUST_SRC", "OPEN_DATE_TXT", "VARCHAR2(10)", "Direct move", "", "Y", "", ""],
    ["CHARTER", "CUST_DIM", "REGION_CD", "VARCHAR2(5)", "STG", "CUST_SRC", "REGION", "VARCHAR2(5)", "Trim and upper case", "UPPER(TRIM(REGION))", "N", "", "UNK"],
    ["CHARTER", "CUST_DIM", "CUST_NM", "VARCHAR2(20)", "STG", "CUST_SRC", "LEGAL_NAME", "VARCHAR2(20)", "Direct move", "", "Y", "", ""],
]


def xlsx() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Mapping"
    for r in ROWS:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def docx() -> bytes:
    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    def p(t):
        return f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"
    def tbl(rows):
        return "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{p(c)}</w:tc>" for c in r) + "</w:tr>" for r in rows) + "</w:tbl>"
    body = p("Customer dimension load - requirements") + p("Region default is TBD with the business.") + tbl(ROWS)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document {W}><w:body>{body}</w:body></w:document>'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", xml)
    return b.getvalue()


def pdf() -> bytes:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=landscape(A4))
    c.setFont("Courier", 7)
    y = 560
    c.drawString(30, y + 20, "Customer dimension mapping")
    for r in ROWS:
        c.drawString(20, y, "  |  ".join(x or "-" for x in r))
        y -= 14
    c.save()
    return b.getvalue()
