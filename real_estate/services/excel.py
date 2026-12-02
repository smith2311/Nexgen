"""Excel templates, imports and exports for the Real Estate module.

The column specifications here are the single source of truth. The downloadable
template, the import parser, the validators and the export all read the same
list, so a template can never offer a column the parser ignores.

openpyxl is already a dependency — the logistics uploaders use it.
"""
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .. import constants as C

# ── styling, matching the logistics upload templates ────────────────────────
HDR_FILL = PatternFill('solid', fgColor='0B1F3A')
HDR_FONT = Font(bold=True, color='FFFFFF', size=10)
REQ_FILL = PatternFill('solid', fgColor='C0392B')
NOTE_FONT = Font(italic=True, size=9, color='6B7280')


# ─────────────────────────────────────────────
# COLUMN SPECS
# ─────────────────────────────────────────────
# key      — model field name
# header   — exact spreadsheet heading
# required — rejected when blank
# kind     — how the cell is parsed and validated
# choices  — allowed values for kind='choice'
MASTER_COLUMNS = [
    {'key': 'country',         'header': 'Country',                   'required': True,  'kind': 'choice', 'choices': C.COUNTRIES},
    {'key': 'city',            'header': 'City',                      'required': True,  'kind': 'text'},
    {'key': 'subsidiary',      'header': 'Subsidiary / Legal Entity', 'required': False, 'kind': 'text'},
    {'key': 'property_type',   'header': 'Property Type',             'required': True,  'kind': 'choice', 'choices': C.PROPERTY_TYPES},
    {'key': 'landlord_vendor', 'header': 'Landlord / Vendor',         'required': True,  'kind': 'text'},
    {'key': 'space_area',      'header': 'Space / Area',              'required': False, 'kind': 'decimal', 'max_digits': 14, 'decimals': 2},
    {'key': 'unit',            'header': 'Unit',                      'required': False, 'kind': 'choice', 'choices': C.UNITS},
    {'key': 'lease_end_date',  'header': 'Lease End Date',            'required': True,  'kind': 'date'},
    {'key': 'monthly_rent',    'header': 'Monthly Rent',              'required': False, 'kind': 'decimal', 'max_digits': 16, 'decimals': 2},
    {'key': 'currency',        'header': 'Currency',                  'required': False, 'kind': 'choice', 'choices': C.CURRENCIES},
    {'key': 'payment_method',  'header': 'Payment Method',            'required': False, 'kind': 'choice', 'choices': C.PAYMENT_METHODS},
]

PAYMENT_COLUMNS = [
    {'key': 'country',           'header': 'Country',          'required': True,  'kind': 'choice', 'choices': C.COUNTRIES},
    {'key': 'city',              'header': 'City',             'required': False, 'kind': 'text'},
    {'key': 'vendor',            'header': 'Vendor',           'required': True,  'kind': 'text'},
    {'key': 'invoice_no',        'header': 'Invoice No.',      'required': True,  'kind': 'text'},
    {'key': 'invoice_date',      'header': 'Invoice Date',     'required': True,  'kind': 'date'},
    {'key': 'payment_due_date',  'header': 'Payment Due Date', 'required': False, 'kind': 'date'},
    {'key': 'payment_date',      'header': 'Payment Date',     'required': False, 'kind': 'date'},
    {'key': 'rent_period',       'header': 'Rent Period',      'required': False, 'kind': 'text'},
    {'key': 'due_amount',        'header': 'Due Amount',       'required': True,  'kind': 'decimal', 'max_digits': 16, 'decimals': 2},
    {'key': 'tax_raw',           'header': 'Tax / VAT',        'required': False, 'kind': 'amount_or_text', 'max_digits': 16, 'decimals': 2},
    {'key': 'vat_percent',       'header': 'VAT %',            'required': False, 'kind': 'decimal', 'max_digits': 7, 'decimals': 4},
    {'key': 'other_charges_raw', 'header': 'Other Charges',    'required': False, 'kind': 'amount_or_text', 'max_digits': 16, 'decimals': 2},
    # Total Due is present in the template so the sheet matches the on-screen
    # column order, but it is recalculated on import — a spreadsheet formula
    # that disagreed with the components would otherwise be trusted over them.
    {'key': 'total_due',         'header': 'Total Due',        'required': False, 'kind': 'ignored'},
    {'key': 'currency',          'header': 'Currency',         'required': True,  'kind': 'choice', 'choices': C.CURRENCIES},
    {'key': 'payment_status',    'header': 'Payment Status',   'required': False, 'kind': 'choice', 'choices': C.PAYMENT_STATUSES},
    {'key': 'remarks',           'header': 'Remarks',          'required': False, 'kind': 'text'},
]

MASTER_SAMPLE = ['Germany', 'Bonn', 'Meril GmbH, Bonn', 'Office + WH',
                 'Rheinweg Immobilien GmbH', 888, 'Sqm', '22-Dec-2025',
                 4250.00, 'EUR', 'Auto-Debit']

PAYMENT_SAMPLE = ['Germany', 'Bonn', 'Rheinweg Immobilien GmbH', 'INV-2026-0042',
                  '01-Aug-2026', '15-Aug-2026', '', "Aug'26", 3520.00,
                  'Included', 0.19, 459.61, '', 'EUR', 'Pending',
                  'Office Rent + Kitchen + Parking']


# ─────────────────────────────────────────────
# TEMPLATE GENERATION
# ─────────────────────────────────────────────
def build_template(columns, sheet_name, sample_row):
    """A .xlsx with the headings and one sample row, plus a reference sheet.

    The guidance and the allowed-value lists live on a SECOND sheet, never below
    the data. An earlier version put them a few rows under the sample, and the
    importer — which reads every non-empty row of the active sheet — happily
    parsed the legend as five more invoices.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    for i, col in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=i, value=col['header'])
        cell.fill = REQ_FILL if col['required'] else HDR_FILL
        cell.font = HDR_FONT
        cell.alignment = Alignment(horizontal='center', vertical='center',
                                   wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = max(
            14, min(30, len(col['header']) + 6))

    for i, value in enumerate(sample_row, start=1):
        ws.cell(row=2, column=i, value=value)

    ws.freeze_panes = 'A2'

    # ── reference sheet ──
    ref = wb.create_sheet('Reference')
    ref.column_dimensions['A'].width = 26
    ref.column_dimensions['B'].width = 110

    ref['A1'] = 'How to use this template'
    ref['A1'].font = Font(bold=True, size=12)

    guidance = [
        ('Required columns', 'Headings shaded red on the data sheet must be '
                             'filled in on every row.'),
        ('Sample row', 'Row 2 of the data sheet is an example. Delete it '
                       'before uploading.'),
        ('Dates', 'Type them as DD-MMM-YYYY (22-Dec-2025), or leave them as '
                  'real Excel dates. Several other common formats are accepted.'),
        ('Tax / Other Charges', 'Enter a number, or the word "Included" when '
                                'the amount is already inside the rent.'),
        ('Total Due', 'Calculated on import from Due Amount + Tax + Other '
                      'Charges. Anything typed into that column is ignored.'),
        ('Vendor', 'Must already exist in the Real Estate Master. Rows naming '
                   'an unknown vendor are reported and skipped.'),
    ]
    row = 3
    for label, text in guidance:
        ref.cell(row=row, column=1, value=label).font = Font(bold=True, size=9)
        ref.cell(row=row, column=2, value=text).font = NOTE_FONT
        row += 1

    row += 1
    ref.cell(row=row, column=1, value='Allowed values').font = Font(bold=True, size=12)
    row += 2
    for col in columns:
        if col['kind'] != 'choice':
            continue
        ref.cell(row=row, column=1, value=col['header']).font = Font(bold=True, size=9)
        ref.cell(row=row, column=2, value=', '.join(col['choices'])).font = NOTE_FONT
        ref.cell(row=row, column=2).alignment = Alignment(wrap_text=True,
                                                          vertical='top')
        row += 1

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def master_template():
    return build_template(MASTER_COLUMNS, 'Real Estate Master', MASTER_SAMPLE)


def payment_template():
    return build_template(PAYMENT_COLUMNS, 'Payment Tracker', PAYMENT_SAMPLE)


# ─────────────────────────────────────────────
# CELL PARSING
# ─────────────────────────────────────────────
# The formats seen in the source spreadsheets, most specific first. %d-%b-%Y is
# the module's display format and so the one users type by hand.
DATE_FORMATS = ['%d-%b-%Y', '%d-%b-%y', '%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d',
                '%d.%m.%Y', '%m/%d/%Y', '%d %b %Y', '%b %d, %Y']


def parse_date(value):
    """(date, error). An empty cell is (None, None) — absent, not invalid."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, datetime):
        return value.date(), None
    if isinstance(value, date):
        return value, None

    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date(), None
        except ValueError:
            continue
    return None, 'not a recognised date ("{}")'.format(text[:24])


def parse_decimal(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)), None

    # Tolerate thousands separators, currency symbols and stray spaces.
    text = re.sub(r'[^\d.\-]', '', str(value).replace(',', ''))
    if not text or text in ('-', '.'):
        return None, 'not a number ("{}")'.format(str(value)[:24])
    try:
        return Decimal(text), None
    except InvalidOperation:
        return None, 'not a number ("{}")'.format(str(value)[:24])


def parse_choice(value, choices):
    """Case- and space-insensitive match, returning the canonical spelling."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    text = str(value).strip()
    lookup = {c.lower().replace(' ', ''): c for c in choices}
    hit = lookup.get(text.lower().replace(' ', ''))
    if hit:
        return hit, None
    return None, 'must be one of: {}'.format(
        ', '.join(choices[:8]) + ('…' if len(choices) > 8 else ''))


def parse_amount_or_text(value):
    """Tax / Other Charges: a number, or free text such as "Included"."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return '', None
    if isinstance(value, (int, float, Decimal)):
        return str(value), None
    text = str(value).strip()
    if text.lower() in C.INCLUDED_TOKENS:
        return text, None
    dec, err = parse_decimal(text)
    if err:
        return None, 'must be a number or "Included" (got "{}")'.format(text[:24])
    return str(dec), None


def check_bounds(value, col):
    """Reject a number the database column cannot physically hold.

    Postgres raises `numeric field overflow` on INSERT for anything too large,
    which surfaced as a 500 and an unhelpful "import failed" — after the user
    had already been told in the preview that the row was ready. Catching it
    here means the offending cell is named in the preview instead.

    A NUMERIC(max_digits, decimals) column stores at most
    (max_digits - decimals) digits to the left of the point.
    """
    if value is None:
        return None
    max_digits = col.get('max_digits')
    if not max_digits:
        return None

    decimals = col.get('decimals', 0)
    whole = max_digits - decimals
    limit = Decimal(10) ** whole
    if abs(value) >= limit:
        # No column name here — parse_cell already prefixes the heading, and
        # naming it twice reads as a stutter.
        return ('value is too large for this column (at most {} digits before '
                'the decimal point)'.format(whole))
    return None


def parse_cell(col, value):
    kind = col['kind']
    if kind == 'ignored':
        return None, None
    if kind == 'date':
        return parse_date(value)

    if kind == 'decimal':
        parsed, err = parse_decimal(value)
        if err:
            return None, err
        bound_err = check_bounds(parsed, col)
        return (None, bound_err) if bound_err else (parsed, None)

    if kind == 'choice':
        return parse_choice(value, col['choices'])

    if kind == 'amount_or_text':
        parsed, err = parse_amount_or_text(value)
        if err:
            return None, err
        # "Included" and other free text carry no number to bound-check.
        if parsed:
            try:
                bound_err = check_bounds(Decimal(parsed), col)
            except InvalidOperation:
                bound_err = None
            if bound_err:
                return None, bound_err
        return parsed, None

    return ('' if value is None else str(value).strip()), None


# ─────────────────────────────────────────────
# SHEET READING
# ─────────────────────────────────────────────
def _norm(text):
    return re.sub(r'[^a-z0-9]', '', str(text or '').lower())


# How far down a sheet to look for the header row. Users routinely paste a
# title or a filter line above the headings; refusing those files because row 1
# was not the header is a needless rejection.
HEADER_SEARCH_ROWS = 12


def _header_index(row):
    """{normalised heading -> column position} for one candidate header row."""
    index = {}
    for i, cell in enumerate(row or []):
        key = _norm(cell)
        if key:
            index.setdefault(key, i)
    return index


def _find_header(wb, columns):
    """Locate the data sheet and its header row anywhere in the workbook.

    Returns (worksheet, header_index, header_row_number, missing_headers).

    Reading `wb.active` was a real defect: Excel saves whichever tab the user
    last clicked as the active one, so a file whose "Reference" tab happened to
    be selected got parsed as if the legend were the data — reporting every
    required column missing and importing nothing. The sheet is now identified
    by what it CONTAINS rather than by which tab was on top.

    Every sheet is scored on how many required headings its best row matches,
    and the best-scoring sheet wins. Ties go to the earliest sheet.
    """
    required = [c['header'] for c in columns if c['required']]
    required_keys = [_norm(h) for h in required]

    best = None   # (matched, sheet_position, ws, index, row_no)

    for position, ws in enumerate(wb.worksheets):
        for row_no, raw in enumerate(ws.iter_rows(values_only=True), start=1):
            if row_no > HEADER_SEARCH_ROWS:
                break
            index = _header_index(raw)
            if not index:
                continue
            matched = sum(1 for k in required_keys if k in index)
            if matched and (best is None or matched > best[0]):
                best = (matched, position, ws, index, row_no)
            # A row carrying every required heading is the header; stop looking.
            if matched == len(required_keys):
                return ws, index, row_no, []

    if best is None:
        return None, None, None, required

    _matched, _pos, ws, index, row_no = best
    missing = [h for h in required if _norm(h) not in index]
    return ws, index, row_no, missing


def _is_formula(value):
    return isinstance(value, str) and value.startswith('=')


def read_sheet(file_obj, columns, max_rows=None):
    """(rows, error). Each row is {'row_no', 'data', 'errors'}.

    ``max_rows``: stop after one data row past it, so the caller can refuse an
    oversized file without first parsing every row of it into memory — a
    sparse 10 MB sheet can hold hundreds of thousands of rows.

    Headings are matched loosely — case, spacing and punctuation are ignored —
    so a sheet that says "Invoice No" still lines up with "Invoice No.".

    The workbook is opened twice: once for values and once for formulas. A
    spreadsheet built by a script rather than by Excel has formulas but no
    cached results, and `data_only=True` returns None for every one of them.
    Without the second pass those cells import as blank and the row still
    reports "ready" — the user's rent column silently arrives empty. Comparing
    the two passes lets an uncalculated formula be reported instead.
    """
    try:
        # A Django UploadedFile may already have been read by an earlier
        # inspection, and a BytesIO may be positioned at its end; either way a
        # bare read() would return nothing and the file would look empty.
        if hasattr(file_obj, 'seek'):
            file_obj.seek(0)
        raw_bytes = file_obj.read()
    except Exception as exc:
        return None, 'Could not read the uploaded file: {}'.format(exc)

    if not raw_bytes:
        return None, 'The uploaded file is empty.'

    try:
        wb = load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
    except Exception:
        # openpyxl says "File is not a zip file" for anything that is not a real
        # .xlsx — a CSV renamed, a truncated download, an .xls with the wrong
        # extension. None of that means anything to the person uploading it.
        return None, (
            'This file is not a readable .xlsx workbook. If it is a CSV or an '
            'older .xls file, open it in Excel and use File > Save As > Excel '
            'Workbook (.xlsx), then upload it again.')

    ws, index, header_row, missing = _find_header(wb, columns)

    if ws is None:
        return None, (
            'No sheet in this file has the expected column headings. Start '
            'from the downloaded template, and keep its heading row intact. '
            'Required columns: {}'.format(', '.join(missing)))

    if missing:
        return None, (
            'Sheet "{}" is missing required column(s): {}'.format(
                ws.title, ', '.join(missing)))

    # Second pass over the same sheet, holding formulas rather than values.
    # Zipped with the value pass below so the two stay row-aligned.
    fwb = None
    try:
        fwb = load_workbook(io.BytesIO(raw_bytes), data_only=False, read_only=True)
        formula_rows = fwb[ws.title].iter_rows(values_only=True)
    except Exception:
        # Non-fatal: without it uncalculated formulas simply go unreported,
        # which is how this behaved before. Never fail the upload over it.
        formula_rows = iter(())

    out = []
    for offset, raw in enumerate(ws.iter_rows(values_only=True), start=1):
        fraw = next(formula_rows, None)

        # Everything up to and including the header row is not data. The header
        # is not always row 1 — see HEADER_SEARCH_ROWS.
        if offset <= header_row:
            continue
        if raw is None or all(v is None or str(v).strip() == '' for v in raw):
            continue

        data, errors = {}, []
        for col in columns:
            if col['kind'] == 'ignored':
                continue
            pos = index.get(_norm(col['header']))
            value = raw[pos] if (pos is not None and pos < len(raw)) else None

            # A formula whose result was never cached reads as an empty cell.
            # Importing that as blank loses data silently, so it is an error.
            if value is None and fraw is not None and pos is not None:
                formula = fraw[pos] if pos < len(fraw) else None
                if _is_formula(formula):
                    errors.append(
                        '{}: contains the formula {} but no calculated result. '
                        'Open the file in Excel and save it, or paste the '
                        'column as values.'.format(
                            col['header'], str(formula)[:24]))
                    continue

            parsed, err = parse_cell(col, value)
            if err:
                errors.append('{}: {}'.format(col['header'], err))
                continue
            if col['required'] and (parsed is None or parsed == ''):
                errors.append('{} is required'.format(col['header']))
                continue
            data[col['key']] = parsed

        out.append({'row_no': offset, 'data': data, 'errors': errors})
        if max_rows is not None and len(out) > max_rows:
            break

    # read_only workbooks hold the archive open until closed.
    wb.close()
    if fwb is not None:
        fwb.close()
    return out, None


# ─────────────────────────────────────────────
# EXPORT
# ─────────────────────────────────────────────
def write_sheet(ws, headers, rows):
    """A styled header row, then ``rows`` — any iterable, read once.

    ``ws`` is a write-only sheet (see workbook_response): each row is streamed
    into the file as it is appended, instead of every value becoming a Cell
    object held until save — a 50k-invoice export was hundreds of MB that way.
    """
    header = []
    for i, h in enumerate(headers, start=1):
        cell = WriteOnlyCell(ws, value=h)
        cell.fill = HDR_FILL
        cell.font = HDR_FONT
        cell.alignment = Alignment(horizontal='center', vertical='center',
                                   wrap_text=True)
        header.append(cell)
        ws.column_dimensions[get_column_letter(i)].width = max(
            12, min(34, len(str(h)) + 6))
    # View settings go in before the first row on a write-only sheet.
    ws.freeze_panes = 'A2'
    ws.append(header)
    for row in rows:
        ws.append(row)
    return ws


def workbook_response(sheets):
    """sheets: [(title, headers, rows)] -> BytesIO of a .xlsx."""
    wb = Workbook(write_only=True)
    for title, headers, rows in sheets:
        # Excel caps sheet names at 31 characters and rejects several symbols.
        ws = wb.create_sheet(title=re.sub(r'[\\/*?:\[\]]', '', title)[:31])
        write_sheet(ws, headers, rows)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
