"""
export_e2c/services/exports.py

Every Excel download in the module. The old pages streamed an HTML table named
.xls; these are real .xlsx workbooks, written in openpyxl's write-only mode so a
large dataset streams row by row.

A reference-list export is the typed columns under their canonical headers,
followed by every other column the uploaded files carried — read back out of
each row's JSON, in the files' own column order — so a download holds
everything that was uploaded, whatever the layout. It doubles as the template:
edit it and upload it back.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from io import BytesIO

import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill

from ..models import E2CUpload
from .sheet import normalize_header

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _cell_value(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, Decimal):
        return float(value)
    return value


def _sheet_title(title):
    """Excel sheet names: at most 31 characters and none of \\ / ? * [ ] :"""
    clean = " ".join(re.sub(r"[\\/?*\[\]:]", " ", title or "").split())
    return clean[:31] or "Data"


def write_workbook(title, headers, rows, widths=None):
    """headers: list[str]; rows: iterable of lists; returns a BytesIO .xlsx."""
    return write_sheets([(title, headers, rows, widths)])


def write_sheets(sheets):
    """sheets: [(title, headers, rows[, widths])] → one BytesIO .xlsx, a sheet each."""
    wb = openpyxl.Workbook(write_only=True)
    for title, headers, rows, *rest in sheets:
        ws = wb.create_sheet(_sheet_title(title))
        for i, w in enumerate((rest[0] if rest else None) or [], start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
        head = []
        for h in headers:
            c = WriteOnlyCell(ws, value=h)
            c.fill, c.font, c.alignment = HEADER_FILL, HEADER_FONT, Alignment(horizontal="center", wrap_text=True)
            head.append(c)
        ws.append(head)
        for row in rows:
            ws.append([_cell_value(v) for v in row])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def ordered_raw(raw, headers):
    """A row's JSON in its file's column order (jsonb does not keep key order)."""
    raw = raw or {}
    out = {k: raw[k] for k in headers if k in raw}
    out.update((k, v) for k, v in raw.items() if k not in out)
    return out


def _extra_keys(ds, queryset):
    """Raw JSON keys no typed field claims, in the uploads' column order."""
    known = set(ds.spec.plain) | {k for (_, k) in ds.spec.positional}
    seen, out = set(), []

    def add(key):
        if key not in seen:
            seen.add(key)
            if normalize_header(key) not in known:
                out.append(key)

    upload_ids = queryset.order_by().values_list("upload_id", flat=True).distinct()
    for headers in (E2CUpload.all_objects.filter(pk__in=upload_ids).order_by("pk")
                    .values_list("headers", flat=True)):
        for key in headers or []:
            add(key)
    # Keys a file carried beyond its header row ("Column N") or from rows with
    # no upload record.
    for raw in queryset.values_list("raw", flat=True).iterator(chunk_size=2000):
        for key in raw or {}:
            add(key)
    return out


def dataset_workbook(ds, queryset):
    cols = ds.grid_cols
    extras = _extra_keys(ds, queryset)
    headers = [c.header for c in cols] + extras

    def rows():
        for obj in queryset.iterator(chunk_size=2000):
            raw = obj.raw or {}
            yield [getattr(obj, c.field) for c in cols] + [raw.get(k) for k in extras]

    return write_workbook(ds.title, headers, rows())


def model_sheet(title, columns, objects):
    """(title, headers, rows) for write_sheets. columns: [(header, accessor)]
    where accessor is a callable, or an attribute name (a key when the objects
    are dicts)."""
    headers = [h for h, _ in columns]

    def get(o, acc):
        if callable(acc):
            return acc(o)
        return o.get(acc) if isinstance(o, dict) else getattr(o, acc)

    def rows():
        for o in objects:
            yield [get(o, acc) for _, acc in columns]

    return title, headers, rows()


def model_workbook(title, columns, objects):
    return write_sheets([model_sheet(title, columns, objects)])


def stamp():
    return dt.datetime.now().strftime("%Y%m%d_%H%M")
