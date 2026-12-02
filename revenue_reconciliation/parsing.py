"""Reading the three source reports: Sales Register, General Ledger, Trial Balance.

Reports arrive as .xlsx / .xlsm / .csv exports from the ERP, and column names
differ between exports. Every field is therefore looked up by a list of
accepted header names (most specific first), and the header row is searched
for in the first rows of the sheet so a report title above it does not matter.

Anything that would make the answer wrong is refused with a message written for
the person who uploaded the file, instead of being guessed at: a missing
required column, an amount that is not a number, a file with too many rows.
Lines that are obviously not data (blank rows, "Total" rows) are skipped and
counted, so they can be shown as a warning.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

ALLOWED_EXTENSIONS = (".xlsx", ".xlsm", ".csv")
MAX_BYTES = 25 * 1024 * 1024
MAX_ROWS = 100_000
HEADER_SEARCH_ROWS = 40
_ZERO = Decimal("0")


class SourceError(ValueError):
    """The file cannot be used. The message is meant to be shown to the uploader."""


# ── what each report may contain ────────────────────────────────────────────

_ACCOUNT = ("accountcode", "glaccountcode", "glaccount", "accountno", "accountnumber",
            "account", "ledgercode", "ledgeraccount", "glcode", "glaccountno")
_ACCOUNT_NAME = ("accountname", "glaccountname", "ledgername", "accountdescription",
                 "glaccountdescription")
_DEBIT = ("perioddebit", "movementdebit", "debitamount", "debit", "dramount", "dr")
_CREDIT = ("periodcredit", "movementcredit", "creditamount", "credit", "cramount", "cr")


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    fields: dict
    required: tuple
    nice_names: dict = field(default_factory=dict)


REGISTER = Source(
    key="register",
    label="Sales Register",
    fields={
        "reference": ("invoiceno", "invoicenumber", "invoicenum", "documentno", "documentnumber",
                      "docno", "docnumber", "billno", "billnumber", "referenceno", "reference",
                      "voucherno", "vouchernumber", "invoice", "document"),
        "date": ("invoicedate", "documentdate", "docdate", "billdate", "postingdate", "date"),
        "customer": ("customername", "customer", "partyname", "party", "soldtoname", "soldto", "buyer"),
        "amount": ("netamount", "netvalue", "netsales", "taxablevalue", "taxableamount",
                   "salesamount", "basicamount", "invoiceamount", "revenue", "amount", "value"),
        "type": ("documenttype", "doctype", "transactiontype", "vouchertype", "type"),
    },
    required=("reference", "amount"),
    nice_names={"reference": "Invoice / document number", "amount": "Net amount"},
)

GENERAL_LEDGER = Source(
    key="gl",
    label="General Ledger",
    fields={
        "account": _ACCOUNT,
        "account_name": _ACCOUNT_NAME,
        "reference": ("documentno", "documentnumber", "docno", "invoiceno", "invoicenumber",
                      "referenceno", "reference", "vouchernumber", "voucherno", "journalno",
                      "entryno", "assignment"),
        "date": ("postingdate", "transactiondate", "entrydate", "voucherdate", "documentdate", "date"),
        "debit": _DEBIT,
        "credit": _CREDIT,
        "text": ("description", "narration", "text", "particulars", "remarks"),
    },
    required=("account", "debit", "credit"),
    nice_names={"account": "Account code", "debit": "Debit", "credit": "Credit"},
)

TRIAL_BALANCE = Source(
    key="tb",
    label="Trial Balance",
    fields={
        "account": _ACCOUNT,
        "account_name": _ACCOUNT_NAME + ("description",),
        "debit": _DEBIT,
        "credit": _CREDIT,
    },
    required=("account", "debit", "credit"),
    nice_names={"account": "Account code", "debit": "Debit (period movement)",
                "credit": "Credit (period movement)"},
)

SOURCES = {source.key: source for source in (REGISTER, GENERAL_LEDGER, TRIAL_BALANCE)}


# ── parsed rows ─────────────────────────────────────────────────────────────

@dataclass
class RegisterRow:
    row: int
    reference: str
    key: str
    date: dt.date | None
    customer: str
    amount: Decimal


@dataclass
class LedgerRow:
    row: int
    account: str
    account_key: str
    account_name: str
    reference: str
    key: str
    date: dt.date | None
    debit: Decimal
    credit: Decimal
    text: str

    @property
    def net(self):
        return self.credit - self.debit


@dataclass
class BalanceRow:
    row: int
    account: str
    account_key: str
    account_name: str
    debit: Decimal
    credit: Decimal

    @property
    def net(self):
        return self.credit - self.debit


@dataclass
class Parsed:
    rows: list
    row_count: int = 0
    skipped_totals: int = 0
    columns: dict = field(default_factory=dict)


# ── cell helpers ────────────────────────────────────────────────────────────

def _header_key(value):
    return re.sub(r"[^a-z0-9]", "", str(value if value is not None else "").lower())


def clean_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", " ", str(value)).strip()


def match_key(value):
    """The form of a document number or account code that is compared: no spaces, upper case."""
    return re.sub(r"\s+", "", clean_text(value)).upper()


def parse_amount(value):
    """A cell as a Decimal. Blank is 0; text that is not a number raises ValueError."""
    if value is None:
        return _ZERO
    if isinstance(value, bool):
        raise ValueError("not a number")
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = str(value).strip()
    if text in ("", "-", "—", "–"):
        return _ZERO
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.endswith("-"):
        negative, text = True, text[:-1]
    cleaned = re.sub(r"[^\d.\-]", "", text.replace(",", ""))
    if cleaned in ("", "-", ".", "-."):
        raise ValueError("not a number")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError("not a number") from None
    return -abs(amount) if negative else amount


_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y",
                 "%d-%b-%y", "%d/%m/%y", "%d %B %Y", "%Y/%m/%d")


def parse_date(value):
    """A date from a cell, or None. Day comes before month in written dates."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 20000 < value < 80000:
        from openpyxl.utils.datetime import from_excel
        converted = from_excel(value)
        return converted.date() if isinstance(converted, dt.datetime) else converted
    text = clean_text(value)
    if not text:
        return None
    for pattern in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _is_total_label(*values):
    for value in values:
        key = _header_key(value)
        if key.startswith(("total", "grandtotal", "subtotal")):
            return True
    return False


# ── reading a file ──────────────────────────────────────────────────────────

def check_upload(uploaded, label):
    """Refuse a file by name and size before anything is read from it."""
    name = (getattr(uploaded, "name", "") or "").lower()
    if name.endswith(".xls"):
        raise SourceError(f"{label}: the old .xls format isn't supported. Save it as .xlsx and try again.")
    if not name.endswith(ALLOWED_EXTENSIONS):
        raise SourceError(f"{label}: please choose an .xlsx or .csv file.")
    if uploaded.size > MAX_BYTES:
        raise SourceError(
            f"{label}: the file is larger than {MAX_BYTES // (1024 * 1024)} MB. "
            "Split it by month and reconcile one month at a time.")


def _csv_rows(uploaded):
    raw = uploaded.read()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("latin-1")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    yield from csv.reader(io.StringIO(text, newline=""), dialect)


def _xlsx_rows(uploaded, label):
    from openpyxl import load_workbook
    try:
        workbook = load_workbook(uploaded, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - a damaged or non-Excel file
        raise SourceError(f"{label}: this could not be read as an Excel file. "
                          "Check that it opens in Excel and is not password-protected.") from exc
    try:
        sheet = workbook.active
        if sheet is None:
            raise SourceError(f"{label}: the workbook has no sheet with data.")
        yield from sheet.iter_rows(values_only=True)
    finally:
        workbook.close()


def _rows(uploaded, label):
    uploaded.seek(0)
    if (uploaded.name or "").lower().endswith(".csv"):
        return _csv_rows(uploaded)
    return _xlsx_rows(uploaded, label)


def _map_headers(cells, source):
    keys = [_header_key(cell) for cell in cells]
    found, used = {}, set()
    for name, aliases in source.fields.items():
        for alias in aliases:
            if alias in keys:
                index = keys.index(alias)
                if index not in used:
                    found[name] = index
                    used.add(index)
                    break
    return found


def _describe_missing(source, missing):
    names = ", ".join(source.nice_names.get(name, name) for name in missing)
    return (f"{source.label}: could not find the column(s) {names}. "
            "Check the header row, or see the column guide on this page.")


def _data_rows(uploaded, source):
    """Yield ``(row_number, cells, mapping)`` for every non-blank data row."""
    mapping = None
    best, best_missing = {}, list(source.required)
    count = 0
    for number, cells in enumerate(_rows(uploaded, source.label), start=1):
        if mapping is None:
            if number > HEADER_SEARCH_ROWS:
                break
            candidate = _map_headers(cells, source)
            missing = [name for name in source.required if name not in candidate]
            if not missing:
                mapping = candidate
                continue
            if len(candidate) > len(best):
                best, best_missing = candidate, missing
            continue
        if not any(clean_text(cell) for cell in cells):
            continue
        count += 1
        if count > MAX_ROWS:
            raise SourceError(
                f"{source.label}: more than {MAX_ROWS:,} rows. "
                "Split it by month and reconcile one month at a time.")
        yield number, cells, mapping
    if mapping is None:
        raise SourceError(_describe_missing(source, best_missing))


def _cell(cells, mapping, name):
    index = mapping.get(name)
    if index is None or index >= len(cells):
        return None
    return cells[index]


def _amount(cells, mapping, name, source, number):
    value = _cell(cells, mapping, name)
    try:
        return parse_amount(value)
    except ValueError:
        raise SourceError(
            f"{source.label}, row {number}: “{clean_text(value)}” in the "
            f"{source.nice_names.get(name, name)} column is not a number.") from None


# ── the three readers ───────────────────────────────────────────────────────

def _is_credit_note(type_text):
    key = _header_key(type_text)
    return bool(key) and ("credit" in key or "return" in key or key in ("cn", "crn"))


def read_register(uploaded):
    rows, parsed = [], Parsed(rows=[])
    for number, cells, mapping in _data_rows(uploaded, REGISTER):
        parsed.columns = mapping
        reference = clean_text(_cell(cells, mapping, "reference"))
        customer = clean_text(_cell(cells, mapping, "customer"))
        if _is_total_label(reference, customer):
            parsed.skipped_totals += 1
            continue
        amount = _amount(cells, mapping, "amount", REGISTER, number)
        if _is_credit_note(_cell(cells, mapping, "type")):
            amount = -abs(amount)
        rows.append(RegisterRow(
            row=number, reference=reference, key=match_key(reference),
            date=parse_date(_cell(cells, mapping, "date")), customer=customer, amount=amount))
    parsed.rows, parsed.row_count = rows, len(rows)
    return parsed


def read_general_ledger(uploaded):
    rows, parsed = [], Parsed(rows=[])
    for number, cells, mapping in _data_rows(uploaded, GENERAL_LEDGER):
        parsed.columns = mapping
        account = clean_text(_cell(cells, mapping, "account"))
        name = clean_text(_cell(cells, mapping, "account_name"))
        if _is_total_label(account, name):
            parsed.skipped_totals += 1
            continue
        if not account:
            raise SourceError(f"{GENERAL_LEDGER.label}, row {number}: the account code is empty.")
        reference = clean_text(_cell(cells, mapping, "reference"))
        rows.append(LedgerRow(
            row=number, account=account, account_key=match_key(account), account_name=name,
            reference=reference, key=match_key(reference),
            date=parse_date(_cell(cells, mapping, "date")),
            debit=_amount(cells, mapping, "debit", GENERAL_LEDGER, number),
            credit=_amount(cells, mapping, "credit", GENERAL_LEDGER, number),
            text=clean_text(_cell(cells, mapping, "text"))))
    parsed.rows, parsed.row_count = rows, len(rows)
    return parsed


def read_trial_balance(uploaded):
    rows, parsed = [], Parsed(rows=[])
    for number, cells, mapping in _data_rows(uploaded, TRIAL_BALANCE):
        parsed.columns = mapping
        account = clean_text(_cell(cells, mapping, "account"))
        name = clean_text(_cell(cells, mapping, "account_name"))
        if _is_total_label(account, name):
            parsed.skipped_totals += 1
            continue
        if not account:
            raise SourceError(f"{TRIAL_BALANCE.label}, row {number}: the account code is empty.")
        rows.append(BalanceRow(
            row=number, account=account, account_key=match_key(account), account_name=name,
            debit=_amount(cells, mapping, "debit", TRIAL_BALANCE, number),
            credit=_amount(cells, mapping, "credit", TRIAL_BALANCE, number)))
    parsed.rows, parsed.row_count = rows, len(rows)
    return parsed
