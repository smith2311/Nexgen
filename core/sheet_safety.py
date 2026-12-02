"""Keep exported spreadsheets from running formulas that arrived as data.

openpyxl stores any text that starts with ``=`` as a *formula*, so a vendor
name, remark or document number typed as ``=HYPERLINK("http://…")`` becomes a
live formula the moment someone opens the export in Excel. CSV is worse: Excel
also treats ``+``, ``-``, ``@``, tab and carriage return at the start of a field
as the start of a formula.

The fix is the standard one: such text is written with a leading apostrophe,
so Excel shows it as text. Numbers are left alone, and so is a negative number
typed as text ("-5") in a CSV.

* :func:`cell_value` / :func:`row` — for values about to be written to a cell.
* :func:`neutralise_workbook` — one pass over a finished (normal, not
  write-only) workbook before it is saved; catches every ``ws.cell(...)`` and
  ``ws.append(...)`` at once.
* :func:`guard_workbook` — for write-only workbooks, which cannot be read back:
  every ``append`` on their sheets is cleaned as it is written.
* :func:`csv_writer` — a ``csv.writer`` that cleans every field.
"""

import csv

from openpyxl.cell.cell import Cell

_CSV_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def cell_value(value):
    """``value`` as it should be written to an .xlsx cell."""
    if isinstance(value, str) and len(value) > 1 and value[0] == "=":
        return "'" + value
    return value


def row(values):
    return [value if isinstance(value, Cell) else cell_value(value) for value in values]


def _is_number(text):
    try:
        float(text)
    except ValueError:
        return False
    return True


def csv_value(value):
    """``value`` as it should be written to a CSV field."""
    if isinstance(value, str) and value and value[0] in _CSV_TRIGGERS and not _is_number(value):
        return "'" + value
    return value


def csv_row(values):
    return [csv_value(value) for value in values]


class _SafeCsvWriter:
    def __init__(self, writer):
        self._writer = writer

    def writerow(self, values):
        return self._writer.writerow(csv_row(values))

    def writerows(self, rows):
        return self._writer.writerows(csv_row(values) for values in rows)


def csv_writer(stream, **kwargs):
    """``csv.writer`` that cleans every field it writes."""
    return _SafeCsvWriter(csv.writer(stream, **kwargs))


def neutralise_workbook(book):
    """Turn every formula cell in a normal workbook into plain text.

    Only for workbooks built from data. A workbook that writes its own
    formulas on purpose (a SUM row) must not be passed here.
    """
    if getattr(book, "write_only", False):
        return book
    for sheet in book.worksheets:
        for cells in sheet.iter_rows():
            for cell in cells:
                if cell.data_type == "f" and isinstance(cell.value, str):
                    cell.value = "'" + cell.value
    return book


def guard_sheet(sheet):
    """Clean every row appended to ``sheet`` from now on."""
    append = sheet.append

    def safe_append(values):
        if isinstance(values, dict):
            return append({key: cell_value(value) for key, value in values.items()})
        return append(row(values))

    sheet.append = safe_append
    return sheet


def guard_workbook(book):
    """Clean every sheet a workbook has now and every sheet it creates later."""
    create_sheet = book.create_sheet

    def safe_create_sheet(*args, **kwargs):
        return guard_sheet(create_sheet(*args, **kwargs))

    book.create_sheet = safe_create_sheet
    if not getattr(book, "write_only", False):
        for sheet in book.worksheets:
            guard_sheet(sheet)
    return book
