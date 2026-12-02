"""
export_e2c/services/sheet.py

The JSON-first spreadsheet reader every Export E2E upload goes through.

Nothing here reads a column by position. For each upload kind a ``Spec`` lists
the fields the module needs and the header spellings each may appear under; a
file is matched against it by *normalized header name*:

    "Billing Doc." / "Billing_Doc" / "billing doc" / "BILLING-DOC"  → "billingdoc"

(the same rule as the old ExportBillingUpload.Normalize, "%" becoming
"percent"). So a column that is added, dropped, renamed within those spellings
or moved never breaks an upload:

* every cell of every row is kept in the row's ``raw`` JSON under the file's own
  header text (a repeated header gets " (2)", " (3)" …), whether or not a field
  claims it;
* a known field whose column is missing just stays empty and is reported;
* only a row's identity field (``Spec.required``) is mandatory.

The worksheet is chosen by content too — the one whose header best matches the
spec — because real files carry pivot/validation sheets ahead of the data (the
sample billing workbook's first sheet is a pivot).

Three file formats are read: .xlsx/.xlsm (openpyxl, streamed), real .xls
(xlrd), and the "Excel" export web applications produce — an HTML ``<table>``
saved with an .xls name. Merigate's Export Shipment Master is one: UTF-16 text
starting ``<table …><tr><td>EId</td>…``. Excel opens it, so users treat it as
Excel; each ``<table>`` in it is read as a sheet.
"""
from __future__ import annotations

import codecs
import datetime as dt
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

HEADER_SCAN_ROWS = 10


def normalize_header(value) -> str:
    """Comparison key for a header: lowercase letters/digits only, % → percent."""
    if value is None:
        return ""
    text = str(value).strip().lower().replace("%", "percent")
    return re.sub(r"[^a-z0-9]", "", text)


# ── SPEC ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Col:
    field: str                    # model field
    header: str                   # canonical header (template + grid label)
    kind: str = "str"             # str | date | dec | dec0 | int | int0
    aliases: tuple = ()           # extra header spellings (any form; normalized here)
    after: str = ""               # only match right after this (normalized) header

    def keys(self):
        return {normalize_header(self.header), *(normalize_header(a) for a in self.aliases)}


@dataclass
class Spec:
    cols: list
    required: tuple               # identity fields a row cannot do without

    def __post_init__(self):
        self.by_field = {}        # field → its canonical Col (the first one listed)
        for c in self.cols:
            self.by_field.setdefault(c.field, c)
        self.plain = {}           # normalized header → Col (no positional rule)
        self.positional = {}      # (previous header, header) → Col
        for c in self.cols:
            for k in c.keys():
                if c.after:
                    self.positional[(normalize_header(c.after), k)] = c
                else:
                    self.plain.setdefault(k, c)


@dataclass
class HeaderMap:
    header_row: list
    field_by_col: dict = field(default_factory=dict)   # col index → Col
    key_by_col: dict = field(default_factory=dict)     # col index → raw JSON key
    column_map: dict = field(default_factory=dict)     # field → source header
    unmapped: list = field(default_factory=list)       # headers kept only in JSON
    missing: list = field(default_factory=list)        # spec headers not in the file

    @property
    def detected_columns(self):
        return len([h for h in self.header_row if h not in (None, "")])

    def missing_required(self, spec):
        return [spec.by_field[f].header for f in spec.required if f not in self.column_map]


def map_headers(header_row, spec: Spec) -> HeaderMap:
    hm = HeaderMap(header_row=list(header_row))
    seen_keys = {}
    prev = ""
    for idx, raw_header in enumerate(header_row):
        norm = normalize_header(raw_header)
        col = spec.positional.get((prev, norm)) or spec.plain.get(norm)
        # First occurrence of a field wins (the old upload's usedDbCols rule).
        if col and norm and col.field not in hm.column_map:
            hm.field_by_col[idx] = col
            hm.column_map[col.field] = str(raw_header).strip()
        if norm:
            prev = norm

        if raw_header in (None, ""):
            base = f"Column {idx + 1}"
        else:
            base = str(raw_header).strip()
        n = seen_keys.get(base, 0) + 1
        seen_keys[base] = n
        key = base if n == 1 else f"{base} ({n})"
        hm.key_by_col[idx] = key
        if idx not in hm.field_by_col and raw_header not in (None, ""):
            hm.unmapped.append(key)

    hm.missing = [c.header for f, c in spec.by_field.items() if f not in hm.column_map]
    return hm


# ── VALUE PARSING ────────────────────────────────────────────────────────────
_BLANKS = {"", "-", "--", "na", "n/a", "nil", "null", "none", "#n/a"}


def _is_blank(value):
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and value.strip().lower() in _BLANKS


def to_str(value, maxlen=None):
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)                    # 3070089020.0 → "3070089020"
    if isinstance(value, dt.datetime):
        value = value.date() if value.time() == dt.time() else value
    text = value.isoformat() if isinstance(value, (dt.date, dt.datetime)) else str(value).strip()
    if text == "":
        return None
    return text[:maxlen] if maxlen else text


# Day-first for slashed dates: this is an Indian business, and "05/04/2025"
# typed by a user here means 5 April. Real Excel date cells arrive as datetimes
# and never reach this list.
_DATE_FORMATS = (
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d",
    "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d-%B-%Y", "%b %d, %Y", "%d/%m/%Y %H:%M:%S",
)
_MONTH_FORMATS = ("%b-%y", "%b-%Y", "%b %Y", "%B %Y", "%b'%y", "%m/%Y", "%Y-%m")


def to_date(value):
    if _is_blank(value):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # An Excel serial that lost its date format (1900 date system).
        if 1 <= value < 2958466:
            return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(value))).date()
        return None
    text = str(value).strip()
    for fmt in _DATE_FORMATS + _MONTH_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def to_decimal(value, default=None):
    if _is_blank(value):
        return default
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
            return d if d.is_finite() else default
        except (InvalidOperation, ValueError):
            return default
    text = str(value).strip().replace(",", "").replace(" ", "").replace(" ", "")
    try:
        d = Decimal(text)
        return d if d.is_finite() else default
    except (InvalidOperation, ValueError):
        return default


def to_int(value, default=None):
    d = to_decimal(value)
    if d is None:
        return default
    return int(d)   # truncates toward zero, as CAST(... AS INT) does


def parse(col: Col, value, maxlen=None):
    if col.kind == "date":
        return to_date(value)
    if col.kind == "dec":
        return to_decimal(value)
    if col.kind == "dec0":
        return to_decimal(value, Decimal("0"))
    if col.kind == "int":
        return to_int(value)
    if col.kind == "int0":
        return to_int(value, 0)
    return to_str(value, maxlen)


def json_value(value):
    """A cell as stored in ``raw``: numbers stay numbers, dates become ISO text."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return int(value) if value.is_integer() and abs(value) < 1e15 else value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if value.time() == dt.time() else value.isoformat()
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    text = str(value).strip()
    return text if text != "" else None


# ── WORKBOOK ACCESS ──────────────────────────────────────────────────────────
class SheetError(Exception):
    """A file that cannot be read as a spreadsheet — shown to the user as-is."""


def _signature(path):
    with open(path, "rb") as fh:
        return fh.read(8)


_BOMS = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))


def _decode_text(data: bytes):
    """Text of a web-exported file: by its byte-order mark, else UTF-8, else
    Windows-1252 (which accepts any byte)."""
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return data.decode(encoding, errors="replace")
    if len(data) > 1 and data[1:2] == b"\x00" and data[:1] != b"\x00":
        return data.decode("utf-16-le", errors="replace")      # UTF-16 without a mark
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _looks_like_html_table(head: bytes):
    text = _decode_text(head).lstrip().lower()
    return text.startswith("<") and ("<table" in text or "<html" in text or "<!doctype" in text)


class _TableParser(HTMLParser):
    """Every top-level <table> as a list of rows of cell text. A colspan
    repeats blanks so later cells stay under their header; a table nested in
    a cell stays part of that cell's text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self._rows = self._row = self._cell = None
        self._span = 1
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._rows = []
            return
        if self._depth != 1:
            return
        if tag == "tr":
            self._end_row()
            self._row = []
        elif tag in ("td", "th"):
            self._end_cell()
            if self._row is None:
                self._row = []
            self._cell = []
            span = dict(attrs).get("colspan") or "1"
            self._span = int(span) if span.isdigit() and 0 < int(span) < 256 else 1
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag == "table":
            if self._depth == 1 and self._rows is not None:
                self._end_row()
                self.tables.append(self._rows)
                self._rows = None
            self._depth = max(0, self._depth - 1)
        elif self._depth != 1:
            return
        elif tag in ("td", "th"):
            self._end_cell()
        elif tag == "tr":
            self._end_row()

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def _end_cell(self):
        if self._cell is not None and self._row is not None:
            text = " ".join("".join(self._cell).split())
            self._row.append(text if text else None)
            self._row.extend([None] * (self._span - 1))
        self._cell = None

    def _end_row(self):
        self._end_cell()
        if self._row is not None and self._rows is not None:
            self._rows.append(self._row)
        self._row = None


def read_html_tables(path):
    """[rows of cell text] for each non-empty table in an HTML file."""
    with open(path, "rb") as fh:
        text = _decode_text(fh.read())
    parser = _TableParser()
    parser.feed(text)
    parser.close()
    if parser._rows:                      # an unclosed last table
        parser._end_row()
        parser.tables.append(parser._rows)
    return [t for t in parser.tables if t]


class Workbook:
    """Uniform row access over .xlsx (openpyxl, streamed), legacy .xls (xlrd)
    and HTML tables saved as .xls."""

    def __init__(self, path):
        head = _signature(path)
        if len(head) < 4:
            raise SheetError("The uploaded file is empty or too small to be an Excel file.")
        self._xls = head[:4] == b"\xd0\xcf\x11\xe0"
        self._html = None
        if not self._xls and head[:2] != b"PK":
            with open(path, "rb") as fh:
                start = fh.read(4096)
            if not _looks_like_html_table(start):
                raise SheetError(
                    "This doesn't look like an Excel file (it may be a .csv, .txt or a corrupted file "
                    "saved with an Excel name). Please upload a genuine .xlsx or .xls workbook.")
            try:
                tables = read_html_tables(path)
            except Exception as exc:  # noqa: BLE001 — any parser failure is a user-facing read error
                raise SheetError(f"Could not read the file's table: {exc}") from exc
            if not tables:
                raise SheetError("The file is a web-page export with no table in it — nothing to read.")
            self._html = {("Sheet1" if i == 0 else f"Table {i + 1}"): rows for i, rows in enumerate(tables)}
            self.sheet_names = list(self._html)
            return
        try:
            if self._xls:
                import xlrd
                self._book = xlrd.open_workbook(path)
                self.sheet_names = self._book.sheet_names()
            else:
                import openpyxl
                self._book = openpyxl.load_workbook(path, read_only=True, data_only=True)
                self.sheet_names = list(self._book.sheetnames)
        except Exception as exc:  # noqa: BLE001 — any parser failure is a user-facing read error
            raise SheetError(f"Could not read the workbook: {exc}") from exc

    def rows(self, sheet_name, start=0):
        """Yield (0-based row index, list of cell values) from ``start``."""
        if self._html is not None:
            for r, values in enumerate(self._html[sheet_name][start:], start=start):
                yield r, list(values)
        elif self._xls:
            import xlrd
            sh = self._book.sheet_by_name(sheet_name)
            for r in range(start, sh.nrows):
                values = []
                for c in range(sh.ncols):
                    cell = sh.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            values.append(xlrd.xldate_as_datetime(cell.value, self._book.datemode))
                        except (ValueError, OverflowError):
                            values.append(cell.value)
                    elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        values.append(None)
                    else:
                        values.append(cell.value)
                yield r, values
        else:
            ws = self._book[sheet_name]
            for r, values in enumerate(ws.iter_rows(min_row=start + 1, values_only=True), start=start):
                yield r, list(values)

    def close(self):
        if self._html is not None:
            return
        if not self._xls:
            self._book.close()
        else:
            self._book.release_resources()


def locate_header(book: Workbook, spec: Spec):
    """Pick the (sheet, header row index, HeaderMap) that best fits the spec:
    a row providing every required field beats one that doesn't, then the most
    mapped fields wins; earlier sheets/rows win ties."""
    best = None
    for name in book.sheet_names:
        for r, values in book.rows(name):
            if r >= HEADER_SCAN_ROWS:
                break
            if not any(v not in (None, "") for v in values):
                continue
            hm = map_headers(values, spec)
            score = (not hm.missing_required(spec), len(hm.column_map))
            if best is None or score > best[0]:
                best = (score, name, r, hm)
    if best is None:
        raise SheetError("The workbook appears to be empty — no header row was found.")
    return best[1], best[2], best[3]


_KIND_LABEL = {"date": "a date", "dec": "a number", "dec0": "a number", "int": "a whole number",
               "int0": "a whole number"}


def cell_problem(col: Col, value, maxlen=None):
    """Why a non-blank cell could not be taken as-is for its field, or None."""
    if _is_blank(value):
        return None
    if col.kind == "date" and to_date(value) is None:
        return f"not {_KIND_LABEL['date']} — left blank"
    if col.kind in ("dec", "dec0", "int", "int0") and to_decimal(value) is None:
        fallback = "0" if col.kind in ("dec0", "int0") else "blank"
        return f"not {_KIND_LABEL[col.kind]} — taken as {fallback}"
    if col.kind == "str" and maxlen:
        text = to_str(value)
        if text and len(text) > maxlen:
            return f"longer than {maxlen} characters — cut to fit (full text kept in the row JSON)"
    return None


def read_records(book: Workbook, sheet_name, header_idx, hm: HeaderMap, maxlen_by_field=None):
    """Yield (excel row number, parsed {field: value}, raw {header: value},
    issues [(header, value, problem)]) for every non-blank data row."""
    maxlen_by_field = maxlen_by_field or {}
    for r, values in book.rows(sheet_name, start=header_idx + 1):
        if not any(not _is_blank(v) for v in values):
            continue
        raw, parsed, issues = {}, {}, []
        for idx, value in enumerate(values):
            key = hm.key_by_col.get(idx)
            if key is None:        # cell beyond the header's last column
                if _is_blank(value):
                    continue
                key = f"Column {idx + 1}"
            raw[key] = json_value(value)
            col = hm.field_by_col.get(idx)
            if col is not None:
                maxlen = maxlen_by_field.get(col.field)
                parsed[col.field] = parse(col, value, maxlen)
                problem = cell_problem(col, value, maxlen)
                if problem:
                    issues.append((key, json_value(value), problem))
        yield r + 1, parsed, raw, issues
