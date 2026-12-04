# s2tm-v1
# s2tm-part2-v1: mappings_index for save/run routing
# s2tm-chunked-v1: JSONL + chunking (superseded)
# s2tm-file-attach-v1: file goes directly to Claude. Service kept only
#                     to report sheet/row counts for UI display.
"""
S2TM service -- file-attach mode.

The xlsx is no longer converted to prompt text; the extension uploads
the file directly to Claude. This service is kept to report basic
metadata (sheet names + row counts) so the UI can show what's about
to be sent before the user clicks Generate.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from typing import Any, Dict, List, Tuple

try:                                    # hardened parser when available
    import defusedxml.ElementTree as ET  # type: ignore
except Exception:                       # noqa: BLE001
    import xml.etree.ElementTree as ET  # expat >= 2.4 already limits entity expansion

log = logging.getLogger("cox_eh.s2tm")

# s2tm-hardening-v2: zip-bomb limits checked before any XML is parsed.
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_COMPRESSION_RATIO = 1000


def check_zip_limits(z: zipfile.ZipFile) -> None:
    """Raise ValueError for archives that would expand dangerously."""
    infos = z.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ValueError(f"Workbook has too many parts ({len(infos)})")
    total = 0
    for zi in infos:
        total += zi.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError(
                f"Workbook expands to more than {MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB; refusing to parse")
        if zi.compress_size and zi.file_size > 1024 * 1024 \
                and zi.file_size / zi.compress_size > MAX_COMPRESSION_RATIO:
            raise ValueError(f"Suspicious compression ratio in {zi.filename}; refusing to parse")


def _natural_key(name: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def _resolve_rel_target(target: str) -> str:
    """Workbook relationship target -> zip member name.
    'worksheets/sheet1.xml' -> 'xl/worksheets/sheet1.xml';
    '/xl/worksheets/sheet1.xml' (absolute) -> 'xl/worksheets/sheet1.xml'."""
    t = (target or "").replace("\\", "/")
    if t.startswith("/"):
        return t.lstrip("/")
    if t.startswith("xl/"):
        return t
    while t.startswith("./"):
        t = t[2:]
    return "xl/" + t

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def parse_xlsx(data: bytes) -> Dict[str, List[List[Any]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        check_zip_limits(z)
        strings: List[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            with z.open("xl/sharedStrings.xml") as f:
                root = ET.parse(f).getroot()
                for si in root.findall(f"{NS_MAIN}si"):
                    parts = [t.text or "" for t in si.iter(f"{NS_MAIN}t")]
                    strings.append("".join(parts))
        rel_to_target: Dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in z.namelist():
            with z.open("xl/_rels/workbook.xml.rels") as f:
                root = ET.parse(f).getroot()
                for rel in root.findall(f"{NS_RELS}Relationship"):
                    rid = rel.attrib.get("Id")
                    target = rel.attrib.get("Target", "")
                    if rid and target:
                        rel_to_target[rid] = _resolve_rel_target(target)
        sheets_meta: List[Tuple[str, str]] = []
        with z.open("xl/workbook.xml") as f:
            root = ET.parse(f).getroot()
            sheets_el = root.find(f"{NS_MAIN}sheets")
            if sheets_el is not None:
                for sheet in sheets_el.findall(f"{NS_MAIN}sheet"):
                    name = sheet.attrib.get("name", "")
                    rid = sheet.attrib.get(f"{NS_R}id", "")
                    sheets_meta.append((name, rid))
        result: Dict[str, List[List[Any]]] = {}
        sheet_files = sorted(
            (n for n in z.namelist()
             if n.startswith("xl/worksheets/") and n.endswith(".xml")),
            key=_natural_key,                  # sheet2 before sheet10
        )
        for idx, (name, rid) in enumerate(sheets_meta):
            target = rel_to_target.get(rid)
            if not target or target not in z.namelist():
                if idx < len(sheet_files):
                    target = sheet_files[idx]
                else:
                    continue
            with z.open(target) as f:
                root = ET.parse(f).getroot()
                result[name] = _parse_sheet(root, strings)
        return result


def _parse_sheet(root, strings: List[str]) -> List[List[Any]]:
    rows: List[List[Any]] = []
    sheet_data = root.find(f"{NS_MAIN}sheetData")
    if sheet_data is None:
        return rows
    for row_el in sheet_data.findall(f"{NS_MAIN}row"):
        row: List[Any] = []
        last_col_idx = -1
        for c in row_el.findall(f"{NS_MAIN}c"):
            col_idx = _col_index_from_a1(c.attrib.get("r", ""))
            while last_col_idx + 1 < col_idx:
                row.append(None)
                last_col_idx += 1
            last_col_idx = col_idx
            t = c.attrib.get("t", "n")
            v_el = c.find(f"{NS_MAIN}v")
            is_el = c.find(f"{NS_MAIN}is")
            val: Any = None
            if t == "s":
                if v_el is not None and v_el.text:
                    try: val = strings[int(v_el.text)]
                    except (ValueError, IndexError): val = None
            elif t == "inlineStr":
                if is_el is not None:
                    val = "".join(tt.text or "" for tt in is_el.iter(f"{NS_MAIN}t"))
            elif t == "b":
                val = (v_el.text or "0") == "1" if v_el is not None else None
            elif t == "str":
                val = v_el.text if v_el is not None else None
            else:
                if v_el is not None and v_el.text:
                    txt = v_el.text
                    try:
                        val = float(txt) if ("." in txt or "e" in txt.lower()) else int(txt)
                    except ValueError:
                        val = txt
            row.append(val)
        rows.append(row)
    return rows


def _col_index_from_a1(addr: str) -> int:
    m = re.match(r"([A-Z]+)\d+", addr or "")
    if not m: return 0
    letters = m.group(1)
    result = 0
    for ch in letters:
        result = result * 26 + (ord(ch) - ord("A") + 1)
    return result - 1


# eh-summarize-targets-v1 + eh-summarize-multi-header-v1
# Scan each sheet for target (schema, table) pairs using either of two
# common Cox mapping-workbook layouts:
#   A. Two-row header: row 0 has TARGET / TRANSFORMATION / SOURCE group
#      cells; row 1 has column headers like 'Schema Name' / 'Table Name';
#      data begins at row 2. Schema/Table are picked from the column-range
#      that falls under the TARGET group cell only.
#   B. Single-row header: row 0 has explicit Target_Schema / Target_Table
#      column headers; data begins at row 1.
# Returns [] when neither layout is recognized (the summarize endpoint
# still works; the historicals banner just won't fire).
# Table name values like 'CONTACT LANGUAGE' get normalized to
# 'CONTACT_LANGUAGE' so they line up with the canonical Oracle name.
_TARGET_GROUP_RX = re.compile(r"^\s*target\b", re.IGNORECASE)
_SCHEMA_COL_RX = re.compile(r"^\s*schema(?:[\s_]*name)?\s*$", re.IGNORECASE)
_TABLE_COL_RX = re.compile(r"^\s*(?:table|table\s*/\s*view)(?:[\s_]*name)?\s*$", re.IGNORECASE)
_LEGACY_SCHEMA_RX = re.compile(r"target[\s_]*schema", re.IGNORECASE)
_LEGACY_TABLE_RX = re.compile(r"target[\s_]*table", re.IGNORECASE)


def _try_two_row_header(rows: List[List[Any]]):
    """Returns (schema_idx, table_idx, data_start_row) or None."""
    if len(rows) < 3:
        return None
    group_row = rows[0]
    col_row = rows[1]
    if not group_row or not col_row:
        return None
    # Find the TARGET cell in the group row
    target_pos = None
    for i, cell in enumerate(group_row):
        if cell is None:
            continue
        if _TARGET_GROUP_RX.match(str(cell)):
            target_pos = i
            break
    if target_pos is None:
        return None
    # The TARGET range ends at the next non-empty group cell
    target_end = len(group_row)
    for i in range(target_pos + 1, len(group_row)):
        cell = group_row[i]
        if cell is not None and str(cell).strip():
            target_end = i
            break
    # Within [target_pos, target_end), find Schema Name and Table Name in row 1
    schema_idx = None
    table_idx = None
    for i in range(target_pos, min(target_end, len(col_row))):
        cell = col_row[i]
        if cell is None:
            continue
        cs = str(cell).strip()
        if schema_idx is None and _SCHEMA_COL_RX.match(cs):
            schema_idx = i
            continue
        if table_idx is None and _TABLE_COL_RX.match(cs):
            table_idx = i
    if schema_idx is None or table_idx is None:
        return None
    return (schema_idx, table_idx, 2)


def _try_single_row_header(rows: List[List[Any]]):
    """Returns (schema_idx, table_idx, data_start_row) or None."""
    if not rows or not rows[0]:
        return None
    schema_idx = None
    table_idx = None
    for i, h in enumerate(rows[0]):
        if h is None:
            continue
        hs = str(h).strip()
        if schema_idx is None and _LEGACY_SCHEMA_RX.search(hs):
            schema_idx = i
            continue
        if table_idx is None and _LEGACY_TABLE_RX.search(hs):
            table_idx = i
    if schema_idx is None or table_idx is None:
        return None
    return (schema_idx, table_idx, 1)


def _extract_target_tables(sheets: Dict[str, List[List[Any]]]) -> List[Dict[str, str]]:
    seen: Dict[tuple, str] = {}
    for sheet_name, rows in sheets.items():
        if not rows or len(rows) < 2:
            continue
        result = _try_two_row_header(rows) or _try_single_row_header(rows)
        if not result:
            continue
        schema_idx, table_idx, data_start = result
        for row in rows[data_start:]:
            if not row:
                continue
            schema = row[schema_idx] if schema_idx < len(row) else None
            table = row[table_idx] if table_idx < len(row) else None
            if schema is None or table is None:
                continue
            schema_str = " ".join(str(schema).split()).upper()
            table_str = " ".join(str(table).split()).upper()
            if not schema_str or not table_str:
                continue
            # Normalize internal whitespace to underscore so 'CONTACT LANGUAGE'
            # matches the canonical Oracle table name 'CONTACT_LANGUAGE'
            schema_str = schema_str.replace(" ", "_")
            table_str = table_str.replace(" ", "_")
            key = (schema_str, table_str)
            if key not in seen:
                seen[key] = sheet_name
    return [
        {"schema": s, "table": t, "source_sheet": sh}
        for (s, t), sh in seen.items()
    ]


def summarize_workbook(data: bytes) -> Dict[str, Any]:
    """Report sheet names + row counts for UI display. The xlsx is NOT
    parsed for content -- only used to count rows. The full file will
    be sent directly to Claude by the frontend."""
    try:
        sheets = parse_xlsx(data)
    except zipfile.BadZipFile:
        raise ValueError("File is not a valid XLSX (zip) archive.")
    except ValueError:
        raise
    except Exception as exc:                                     # noqa: BLE001
        raise ValueError(f"Failed to parse XLSX: {exc}")
    if not sheets:
        raise ValueError("No sheets found in workbook.")
    sheet_row_counts: Dict[str, int] = {}
    for name, rows in sheets.items():
        non_empty = [r for r in rows if r and any(
            (None if c is None else str(c).strip()) for c in r
        )]
        if non_empty:
            # Header rows: 2 for the TARGET/SOURCE group layout, else 1
            header_rows = 2 if _try_two_row_header(rows) else 1
            sheet_row_counts[name] = max(0, len(non_empty) - header_rows)
        else:
            sheet_row_counts[name] = 0
    total = sum(sheet_row_counts.values())
    return {
        "sheet_names": list(sheet_row_counts.keys()),
        "sheet_row_counts": sheet_row_counts,
        "total_mappings": total,
        # eh-summarize-targets-v1: list of {schema, table, source_sheet} dicts
        "target_tables": _extract_target_tables(sheets),
    }
