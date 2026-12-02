"""
Excel dump upload for the Cardio Stock Audit scanner.

Reps keep their scans in the "Cardio Stock Audit" workbook: one sheet per
product family (Stents, Baloons, MyVal & Accessories) with the raw scan pasted
into "Scan Data" and formulas splitting it into GTIN, batch, serial and expiry,
plus a "Formula" sheet mapping GTIN to brand, material and description.

Every column is found by its header name (excel_dump_columns.json), never by
its position, so reordered, added or deleted columns don't break an upload.
Each usable row comes back as a JSON record keyed by field name. The format is
picked from the file's content rather than its extension, so .xlsx, .xlsm,
.xltx, .xls, .xlsb, .ods, .csv/.tsv and HTML tables saved as .xls all work.
"""

import csv
import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from .gs1_parser_openai import GS1Parser

# The blank workbook offered for download on the scanner page (sample rows + Formula master)
TEMPLATE_PATH = Path(__file__).with_name("excel_dump_template.xlsx")

with open(Path(__file__).with_name("excel_dump_columns.json"), encoding="utf-8") as _fh:
    COLUMN_ALIASES = {k: v for k, v in json.load(_fh).items() if not k.startswith("_")}


def _norm_header(value):
    return re.sub(r"[^a-z0-9]", "", str(value if value is not None else "").lower())


_HEADER_TO_FIELD = {_norm_header(alias): field for field, aliases in COLUMN_ALIASES.items() for alias in aliases}

MAX_ROWS = 10000
HEADER_SEARCH_ROWS = 25

# A sheet holding any of these columns is a scan sheet; one with a GTIN and a
# material/description but none of these is a GTIN master like "Formula".
_SCAN_FIELDS = {"scan_data", "serial_number", "batch_number"}

# "My Remarks" = "Sample" flags the template's example rows (kept as their remark);
# "Start from here" only tells the rep where to begin, so it is not a remark.
_SAMPLE_MARKER = "sample"
_INSTRUCTION_MARKERS = {"start from here"}

# What the template's formulas leave behind in rows nobody filled in.
_JUNK = {
    "", "-", "0", "false", "true", "none", "nan", "nat",
    "#value!", "#n/a", "#ref!", "#div/0!", "#name?", "#num!", "#null!",
}

_DATE_FORMATS = (
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d",
    "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%d/%m/%y", "%d-%m-%y", "%b %d, %Y",
)


class ExcelDumpError(ValueError):
    """The upload can't be used; the message is safe to show the user."""


# ── Reading any spreadsheet format into (sheet name, rows of cell values) ────


def read_sheets(data, filename=""):
    if not data:
        raise ExcelDumpError("The file is empty.")
    if data[:4] == b"PK\x03\x04":
        try:
            names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
        except zipfile.BadZipFile as e:
            raise ExcelDumpError("The file is damaged and can't be opened.") from e
        if "xl/workbook.bin" in names:
            return _read_with_pandas(data, "pyxlsb")
        if "content.xml" in names and "mimetype" in names:
            return _read_with_pandas(data, "odf")
        if "xl/workbook.xml" in names:
            return _read_openpyxl(data)
        raise ExcelDumpError("This is a zip archive, not a spreadsheet.")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _read_xls(data)
    return _read_text(data, filename)


def _read_openpyxl(data):
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        return [
            (ws.title, [list(row) for row in ws.iter_rows(values_only=True)])
            for ws in wb.worksheets
            if hasattr(ws, "iter_rows")
        ]
    finally:
        wb.close()


def _read_xls(data):
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as e:
        raise ExcelDumpError(
            "Couldn't open this .xls file. If it is password-protected, remove the password and upload again."
        ) from e
    sheets = []
    for sh in book.sheets():
        rows = []
        for r in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                    except Exception:
                        row.append(cell.value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    row.append("#N/A")
                else:
                    row.append(cell.value)
            rows.append(row)
        sheets.append((sh.name, rows))
    return sheets


def _read_with_pandas(data, engine):
    import pandas as pd

    try:
        frames = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, dtype=object, engine=engine)
    except ImportError as e:
        package = {"pyxlsb": "pyxlsb", "odf": "odfpy"}[engine]
        raise ExcelDumpError(f"The server needs the '{package}' package to read this format.") from e
    return [(str(name), df.astype(object).where(df.notna(), None).values.tolist()) for name, df in frames.items()]


def _read_text(data, filename):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    if "\x00" in text:
        raise ExcelDumpError("Unsupported file type. Upload an Excel workbook or a CSV file.")

    stripped = text.lstrip().lower()
    if stripped.startswith("<") and "<table" in stripped:
        return _read_html(text)

    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    name = Path(filename or "").stem or "Sheet1"
    return [(name, list(csv.reader(io.StringIO(text), dialect)))]


def _read_html(text):
    import pandas as pd

    try:
        tables = pd.read_html(io.StringIO(text))
    except ValueError as e:
        raise ExcelDumpError("No table found in this file.") from e
    sheets = []
    for i, df in enumerate(tables, start=1):
        rows = df.astype(object).where(df.notna(), None).values.tolist()
        if not isinstance(df.columns, pd.RangeIndex):
            rows.insert(0, [str(c) for c in df.columns])
        sheets.append((f"Table {i}", rows))
    return sheets


# ── Cell values ──────────────────────────────────────────────────────────────


def _text(value):
    """Cell value as trimmed text, or None for blanks and formula leftovers."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if value != value:  # NaN
            return None
        if value.is_integer():
            value = int(value)
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    text = re.sub(r"[\x00-\x1F\x7F]", "", str(value)).strip()
    return None if text.lower() in _JUNK else text


def _digits(value):
    text = _text(value)
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    return digits or None


def _iso_date(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        # Excel day number (1954-2119) — what .xlsb and CSV exports hold for dates.
        if 20000 < value < 80000:
            return (date(1899, 12, 30) + timedelta(days=int(value))).isoformat()
        return None
    text = _text(value)
    if not text:
        return None
    text = text.replace("T", " ").split(".")[0] if re.match(r"\d{4}-\d{2}-\d{2}T", text) else text
    for candidate in (text, text.split(" ")[0]):
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(candidate, fmt).date().isoformat()
            except ValueError:
                continue
    # GS1-style YYMMDD typed into the Expiry column
    if re.fullmatch(r"\d{6}", text):
        converted = GS1Parser.convert_date(text)
        if converted != text:
            return converted
    return None


def _valid_iso(value):
    try:
        return date.fromisoformat(value).isoformat() if value else None
    except ValueError:
        return None


def _col_letter(index):
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


# ── Sheets → JSON rows ───────────────────────────────────────────────────────


def _find_header(rows):
    """Row index of the header and {field: [column, ...]} for the best match."""
    best_score, best_idx, best_cols = 0, None, {}
    for idx, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        columns = {}
        for col, cell in enumerate(row):
            if isinstance(cell, str):
                field = _HEADER_TO_FIELD.get(_norm_header(cell))
                if field:
                    columns.setdefault(field, []).append(col)
        if len(columns) > best_score:
            best_score, best_idx, best_cols = len(columns), idx, columns
    return (best_idx, best_cols) if best_score >= 2 else (None, {})


def _first(row, cols):
    """First usable value among a field's columns (a header can repeat, e.g. two "Serial Number")."""
    for col in cols or ():
        if col < len(row) and _text(row[col]) is not None:
            return row[col]
    return None


def _read_master(rows, header_idx, columns):
    master = {}
    for row in rows[header_idx + 1:]:
        gtin = _digits(_first(row, columns.get("gtin_code")))
        if not gtin:
            continue
        master[gtin] = {
            "material_code": _text(_first(row, columns.get("material_code"))),
            "product_name": _text(_first(row, columns.get("product_name"))),
            "brand": _text(_first(row, columns.get("brand"))),
        }
    return master


def _build_row(sheet, row_no, row, columns):
    """One sheet row as a JSON record (template examples flagged "sample"), None if blank."""
    def get(field):
        return _first(row, columns.get(field))

    raw_scan = get("scan_data")
    scan = _text(raw_scan)
    serial_cell = _text(get("serial_number"))
    gtin_cell = _digits(get("gtin_code"))
    batch_cell = _text(get("batch_number"))
    if not (scan or serial_cell or gtin_cell or batch_cell):
        return None

    my_remarks = _text(get("my_remarks")) or ""

    issues = []
    parsed = {}
    if isinstance(raw_scan, (int, float)) and not isinstance(raw_scan, bool) and abs(raw_scan) >= 1e15:
        # Excel keeps 15 digits, so an all-digit scan stored as a number has lost the rest.
        issues.append("Scan saved as a number in Excel — digits lost")
        scan = None
    elif scan:
        parsed = GS1Parser.parse(GS1Parser.normalise(scan), use_openai=False)
        if not any(parsed.get(k) for k in ("gtin_code", "serial_number", "batch_number", "expiry_date")):
            issues.append("Scan not recognised")

    # The barcode itself is authoritative for what it encodes; the sheet's own
    # columns (mostly formulas over the same scan) fill whatever it doesn't.
    serial = parsed.get("serial_number") or serial_cell
    gtin = _digits(parsed.get("gtin_code")) or gtin_cell
    batch = parsed.get("batch_number") or batch_cell

    # The sheet's GTIN column ("Trim") is a formula slicing the same cell, so a
    # row whose scan is not a barcode yields digit soup — "1510364284" out of
    # "PMTVD15-10364284". Storing that is worse than storing nothing: it looks
    # authoritative in exports, never matches the GTIN master, and can collide
    # in the import duplicate key. Keep it only if it is a real GTIN.
    bad_gtin = None
    if gtin and not GS1Parser.valid_gtin(gtin):
        bad_gtin, gtin = gtin, None
    expiry = _valid_iso(parsed.get("expiry_date")) or _iso_date(get("expiry_date"))

    qty_text = _digits(get("quantity"))
    quantity = int(qty_text) if qty_text and 0 < int(qty_text) < 100000 else 1

    remarks = []
    for text in (my_remarks, _text(get("rep_remarks"))):
        if text and text.lower() not in _INSTRUCTION_MARKERS and text not in remarks:
            remarks.append(text)

    if bad_gtin:
        issues.append("GTIN not valid")
    elif not gtin:
        issues.append("No GTIN")
    if not expiry:
        issues.append("No expiry")

    return {
        "sheet": sheet,
        "row": row_no,
        "scan_data": scan or "",
        "serial_number": serial or "",
        "gtin_code": gtin or "",
        "material_code": _text(get("material_code")) or "",
        "product_name": _text(get("product_name")) or "",
        "brand": _text(get("brand")) or "",
        "batch_number": batch or "",
        "expiry_date": expiry or "",
        "quantity": quantity,
        "remarks": remarks,  # saved as the product's 💬 remarks
        "expired": is_expired(expiry),
        # The template's worked examples: shown in the preview but left out unless the rep includes them
        "sample": my_remarks.lower() == _SAMPLE_MARKER,
        "issues": issues,
    }


def _gtin_keys(gtin):
    return [gtin, gtin.zfill(14), gtin.lstrip("0")]


def _fill_from_masters(rows, file_master):
    """Fill material/description/brand from the GTIN master table, then the file's own GTIN sheet."""
    from .models import GTINMaterialMapping

    wanted = {key for r in rows if r["gtin_code"] for key in _gtin_keys(r["gtin_code"])}
    db_master = {}
    for m in GTINMaterialMapping.objects.filter(gtin_code__in=wanted):
        db_master[m.gtin_code] = {
            "material_code": m.material_code,
            "product_name": m.product_name or m.material_description or m.product_desc,
            "brand": m.brand,
        }

    for r in rows:
        if not r["gtin_code"]:
            continue
        sources = [
            master[key]
            for master in (db_master, file_master)
            for key in _gtin_keys(r["gtin_code"])
            if key in master
        ]
        for field in ("material_code", "product_name", "brand"):
            if not r[field]:
                r[field] = next((s[field] for s in sources if s.get(field)), "") or ""
        if not r["material_code"]:
            r["issues"].append("GTIN not in master")


def extract(data, filename=""):
    """
    Parse an uploaded dump. Returns {"sheets": [...], "rows": [...], "samples": n}.
    Raises ExcelDumpError when nothing usable is found.
    """
    try:
        sheets = read_sheets(data, filename)
    except ExcelDumpError:
        raise
    except Exception as e:
        raise ExcelDumpError(f"Couldn't read the file: {e}") from e

    summaries, rows, file_master, samples = [], [], {}, 0
    for name, sheet_rows in sheets:
        header_idx, columns = _find_header(sheet_rows)
        if header_idx is None:
            summaries.append({"name": name, "role": "ignored", "rows": 0})
            continue

        header = sheet_rows[header_idx]
        mapped = {field: f"{header[cols[0]]} ({_col_letter(cols[0])})" for field, cols in columns.items()}

        if not (_SCAN_FIELDS & columns.keys()):
            if "gtin_code" in columns and ({"material_code", "product_name"} & columns.keys()):
                found = _read_master(sheet_rows, header_idx, columns)
                file_master.update(found)
                summaries.append({"name": name, "role": "gtin_master", "rows": len(found), "columns": mapped})
            else:
                summaries.append({"name": name, "role": "ignored", "rows": 0})
            continue

        count = sheet_samples = 0
        for offset, raw in enumerate(sheet_rows[header_idx + 1:], start=header_idx + 2):
            record = _build_row(name, offset, raw, columns)
            if record is None:
                continue
            rows.append(record)
            if record["sample"]:
                sheet_samples += 1
            else:
                count += 1
            if len(rows) > MAX_ROWS:
                raise ExcelDumpError(f"Too many rows — upload at most {MAX_ROWS:,} at a time.")
        samples += sheet_samples
        summaries.append({"name": name, "role": "scans", "rows": count, "samples": sheet_samples, "columns": mapped})

    if not any(s["role"] == "scans" for s in summaries):
        raise ExcelDumpError(
            "No sheet has a recognisable header row. Expected columns like "
            "'Scan Data', 'Serial Number', 'GTIN', 'Batch No', 'Expiry Date'."
        )

    _fill_from_masters(rows, file_master)
    return {"sheets": summaries, "rows": rows, "samples": samples}


def is_expired(iso_date, today=None):
    """Matches the workbook's Status formula: expiry on or before today is expired."""
    try:
        return date.fromisoformat(iso_date) <= (today or date.today())
    except (TypeError, ValueError):
        return False
