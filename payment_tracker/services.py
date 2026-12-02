import csv
import datetime as dt
import io
import re
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import chain

import openpyxl
from django.db import transaction

from vendorlink.fx import currency_for_country

from .fx import resolve_rates
from .models import CountryCurrency, PaymentRecord, PaymentUpload

_BATCH_SIZE = 500
_CENT = Decimal("0.01")
_VALID_CURRENCY = re.compile(r"^[A-Z]{3}$")
_BILL_SECTION_TITLE = "bill level input enter update payment details"
_PAYMENT_STATUS_HEADER = "payment status"
_DATE_FORMATS = (
    "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y",
    "%d-%b-%Y", "%d %b %Y", "%d %B %Y",
)
_TOTAL_AMOUNT_TERMS = (
    "invoice amount", "bill amount", "total amount", "gross amount", "invoice value",
)
_PAID_VALUES = {
    "paid", "fully paid", "settled", "complete", "completed", "closed",
    "cleared", "payment received",
}


def _header_key(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _clean_header_row(values):
    headers = []
    seen = set()
    for value in values:
        base_label = str(value).strip() if value is not None else ""
        if not base_label:
            headers.append("")
            continue
        label = base_label
        suffix = 2
        while label in seen:
            label = f"{base_label} ({suffix})"
            suffix += 1
        headers.append(label)
        seen.add(label)
    return headers


def _choose_header(rows):
    candidates = list(rows)
    if not candidates:
        raise ValueError("The uploaded sheet is empty.")

    bill_id_names = {"bill id", "invoice id", "invoice no", "invoice number", "bill no", "bill number"}

    def is_bill_header(row):
        keys = {_header_key(value) for value in row if value not in (None, "")}
        return (
            bool(keys & bill_id_names)
            and bool(keys & {"country", "country name"})
            and any(_PAYMENT_STATUS_HEADER in key or key == "status" for key in keys)
        )

    section_index = next(
        (
            index
            for index, row in enumerate(candidates)
            if any(_BILL_SECTION_TITLE in _header_key(value) for value in row if value is not None)
        ),
        None,
    )
    if section_index is not None:
        for index in range(section_index + 1, min(section_index + 9, len(candidates))):
            if is_bill_header(candidates[index]):
                return index, _clean_header_row(candidates[index])
        raise ValueError(
            "Found the bill-level input section, but its header row must include Bill ID, Country, and Payment Status."
        )

    for index, row in enumerate(candidates[:20]):
        if is_bill_header(row):
            return index, _clean_header_row(row)

    raise ValueError(
        "Could not find the bill-level table. Include its title or headers for Bill ID, Country, and Payment Status."
    )


def _nonempty_rows(rows, blank_limit=12):
    blanks = 0
    for row in rows:
        if any(value not in (None, "") for value in row):
            blanks = 0
            yield row
        else:
            blanks += 1
            if blanks >= blank_limit:
                return


def _rows_after_header(sample, iterator, header_index):
    return _nonempty_rows(chain(sample[header_index + 1 :], iterator))


def _json_value(value):
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


@contextmanager
def _read_rows(uploaded_file, original_name):
    extension = original_name.rsplit(".", 1)[-1].lower()
    with uploaded_file.open("rb") as file_obj:
        if extension == "csv":
            text = io.TextIOWrapper(file_obj, encoding="utf-8-sig", newline="")
            try:
                iterator = csv.reader(text)
                sample = []
                for _ in range(100):
                    try:
                        sample.append(next(iterator))
                    except StopIteration:
                        break
                header_index, headers = _choose_header(sample)
                yield headers, _rows_after_header(sample, iterator, header_index)
            finally:
                text.detach()
            return

        workbook = openpyxl.load_workbook(file_obj, read_only=True, data_only=True)
        try:
            if not workbook.worksheets:
                raise ValueError("The uploaded workbook has no worksheets.")
            sheet = workbook.worksheets[0]
            iterator = sheet.iter_rows(values_only=True)
            sample = []
            for _ in range(100):
                try:
                    sample.append(next(iterator))
                except StopIteration:
                    break
            header_index, headers = _choose_header(sample)
            yield headers, _rows_after_header(sample, iterator, header_index)
        finally:
            workbook.close()


def _lookup_header(headers, predicates):
    for index, header in enumerate(headers):
        key = _header_key(header)
        if predicates(key):
            return index
    return None


def _month_from_text(text):
    for date_format in (*_DATE_FORMATS, "%B %Y", "%b %Y", "%B", "%b"):
        try:
            parsed = dt.datetime.strptime(text, date_format)
        except ValueError:
            continue
        return parsed.strftime("%b") if parsed.year == 1900 else parsed.strftime("%Y-%m")

    year_first = re.search(r"\b(20\d{2})[-/ ](0?[1-9]|1[0-2])\b", text)
    if year_first:
        return f"{year_first.group(1)}-{int(year_first.group(2)):02d}"
    month_first = re.search(r"\b(0?[1-9]|1[0-2])[-/ ](20\d{2})\b", text)
    if month_first:
        return f"{month_first.group(2)}-{int(month_first.group(1)):02d}"
    return ""


def _date_month(values, headers):
    bill_date = _bill_date(values, headers)
    if bill_date:
        return bill_date.strftime("%Y-%m")

    idx = _lookup_header(headers, lambda key: key == "month")
    value = values[idx] if idx is not None and idx < len(values) else None
    if value not in (None, ""):
        month = _month_from_text(str(value).strip())
        if month:
            return month
    return ""


def _bill_date(values, headers):
    idx = _lookup_header(headers, lambda key: "invoice date" in key or "bill date" in key)
    if idx is None:
        idx = _lookup_header(headers, lambda key: key in {"date", "document date"})
    value = values[idx] if idx is not None and idx < len(values) else None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None

    text = value.strip()
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for date_format in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, date_format).date()
        except ValueError:
            continue
    return None


def _parse_amount(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        amount = Decimal(str(value))
        return amount if amount.is_finite() else None
    text = str(value).strip()
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()").replace(" ", "")
    text = re.sub(r"(?i)[A-Z]{3}", "", text)
    text = re.sub(r"(?i)RM", "", text)
    text = text.replace("₹", "").replace("$", "").replace("€", "").replace("£", "")
    if "," in text and "." in text and text.rfind(",") > text.rfind("."):
        text = text.replace(".", "").replace(",", ".")
    elif "," in text and "." not in text and len(text.rsplit(",", 1)[-1]) in {1, 2}:
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        amount = Decimal(text)
        if not amount.is_finite():
            return None
        return -amount if negative else amount
    except (InvalidOperation, ValueError):
        return None


def _payment_status(values, headers):
    idx = _lookup_header(
        headers,
        (lambda key: key in {"status", _PAYMENT_STATUS_HEADER, "paid status", "bill status"}
         or _PAYMENT_STATUS_HEADER in key or "paid status" in key),
    )
    value = str(values[idx]).strip().casefold() if idx is not None and idx < len(values) and values[idx] else ""
    normalized = _header_key(value)
    is_paid = normalized in _PAID_VALUES or normalized.startswith("paid ")
    return PaymentRecord.PaymentStatus.PAID if is_paid else PaymentRecord.PaymentStatus.PENDING


# ── Columns ──────────────────────────────────────────────────────────────────
#: The three columns this module fills in, under the names the workbook uses.
#: When a file lacks one of them it is added, so the bill table always shows
#: the currency, the rate used and the converted amount side by side.
OUTPUT_CURRENCY = "Currency"
OUTPUT_FX_RATE = "FX Rate to INR"
OUTPUT_AMOUNT_INR = "Amount (INR)"

#: Rates are stored to 8 places on the bill and the INR amount is worked out
#: from that stored figure, so local × the rate shown = the INR shown.
_RATE_ON_BILL = Decimal("0.00000001")


def _is_local_amount(key):
    return ("local" in key and ("amount" in key or "amt" in key)) and "inr" not in key


def _is_inr_amount(key):
    return key in {"amount inr", "inr amount", "amount in inr"} or key.endswith(" amount inr")


def _columns(headers):
    """Where each field the conversion needs lives in this file, or ``None``."""
    find = lambda predicate: _lookup_header(headers, predicate)  # noqa: E731 - local shorthand
    local = find(_is_local_amount)
    if local is None:
        # No "(Local)" column: a plain bill/invoice amount is the local figure.
        local = find(lambda key: any(term in key for term in _TOTAL_AMOUNT_TERMS)
                     and "inr" not in key and "paid" not in key and "pending" not in key)
    return {
        "country": find(lambda key: key in {"country", "country name", "bill country", "vendor country"}),
        "service": find(lambda key: key in {"service provider", "service", "provider", "service type"}
                        or "service provider" in key),
        "local": local,
        "currency": find(lambda key: key in {"currency", "currency code", "ccy", "curr"}),
        "fx": find(lambda key: key in {"fx rate to inr", "fx rate", "exchange rate", "rate to inr"}),
        "inr": find(_is_inr_amount),
        "paid": find(lambda key: "paid amount" in key or "amount paid" in key
                     or "payment received" in key or "amount received" in key),
        "pending": find(lambda key: "pending amount" in key or "amount pending" in key),
    }


def _cell(values, index):
    return values[index] if index is not None and index < len(values) else None


def _text(values, index):
    value = _cell(values, index)
    return "" if value is None else str(value).strip()


# ── One bill ─────────────────────────────────────────────────────────────────
@dataclass
class _Bill:
    row_number: int
    values: list
    country: str
    service_provider: str
    bill_date: dt.date | None
    bill_month: str
    status: str
    currency: str
    currency_from_country: bool
    local_amount: Decimal | None
    local_text: str
    file_inr: Decimal | None


def _read_bill(row_number, values, headers, cols, country_currencies):
    country = _text(values, cols["country"])
    written = _text(values, cols["currency"]).upper()
    currency = (
        written if _VALID_CURRENCY.fullmatch(written)
        else _currency_for_country(country, country_currencies)
    )
    local = _parse_amount(_cell(values, cols["local"]))
    return _Bill(
        row_number=row_number,
        values=values,
        country=country,
        service_provider=_text(values, cols["service"]),
        bill_date=_bill_date(values, headers),
        bill_month=_date_month(values, headers),
        status=_payment_status(values, headers),
        currency=currency,
        currency_from_country=not _VALID_CURRENCY.fullmatch(written),
        local_amount=local.quantize(_CENT) if local is not None else None,
        local_text=_text(values, cols["local"]),
        file_inr=_parse_amount(_cell(values, cols["inr"])),
    )


def _currency_for_country(country, configured):
    """Use an active country-master entry first, then the existing ISO mapping."""
    key = " ".join(country.split()).casefold()
    if key in configured:
        return configured[key] or ""
    return currency_for_country(country)


def _country_currency_map():
    return {
        " ".join(name.split()).casefold(): code if active else ""
        for name, code, active in CountryCurrency.objects.values_list(
            "country_name", "currency_code", "is_active"
        )
    }


def _converted(amount, rate):
    return None if amount is None or rate is None else (amount * rate).quantize(_CENT)


def _split_paid_pending(bill, amount_inr, rate, headers, cols):
    """``(paid, pending)`` in INR — from the file's own columns if it has them,
    otherwise from the status: a paid bill is wholly paid, a pending one wholly
    pending. An amount that cannot be known stays ``None``; it is never 0."""
    def from_column(key):
        index = cols[key]
        value = _parse_amount(_cell(bill.values, index))
        if value is None:
            return None
        return value.quantize(_CENT) if "inr" in _header_key(headers[index]) else _converted(value, rate)

    paid, pending = from_column("paid"), from_column("pending")
    if cols["paid"] is None and cols["pending"] is None:
        if bill.status == PaymentRecord.PaymentStatus.PAID:
            return amount_inr, Decimal("0")
        return Decimal("0"), amount_inr
    if pending is None and amount_inr is not None and paid is not None:
        pending = max(amount_inr - paid, Decimal("0"))
    return paid, pending


def _put(raw_data, headers, index, label, value):
    """Write a computed value into the file's own column, or the added one."""
    raw_data[headers[index] if index is not None else label] = value


def _build_record(upload, bill, headers, cols, quotes):
    quote = quotes.get((bill.currency, bill.bill_date))
    rate = quote.rate.quantize(_RATE_ON_BILL) if quote else None
    if bill.local_amount is not None:
        amount_inr = _converted(bill.local_amount, rate)
    else:
        # Nothing in local currency: an INR figure the file already carries is
        # the amount itself.
        amount_inr = bill.file_inr.quantize(_CENT) if bill.file_inr is not None else None
    paid, pending = _split_paid_pending(bill, amount_inr, rate, headers, cols)

    raw_data = {
        headers[index]: _json_value(value)
        for index, value in enumerate(bill.values[: len(headers)])
        if headers[index]
    }
    _put(raw_data, headers, cols["currency"], OUTPUT_CURRENCY, bill.currency or None)
    _put(raw_data, headers, cols["fx"], OUTPUT_FX_RATE, f"{rate.normalize():f}" if rate is not None else None)
    _put(raw_data, headers, cols["inr"], OUTPUT_AMOUNT_INR, str(amount_inr) if amount_inr is not None else None)

    return PaymentRecord(
        upload=upload,
        row_number=bill.row_number,
        country=bill.country[:150],
        service_provider=bill.service_provider[:150],
        bill_month=bill.bill_month,
        bill_date=bill.bill_date,
        payment_status=bill.status,
        currency=bill.currency,
        local_amount=bill.local_amount,
        fx_rate_to_inr=rate,
        fx_rate_date=quote.effective_date if quote else None,
        amount=amount_inr,
        paid_amount=paid,
        pending_amount=pending,
        raw_data=raw_data,
    )


def _output_headers(headers, cols):
    """The file's headers, plus any of the three computed columns it lacks."""
    extra = [
        label for label, key in (
            (OUTPUT_CURRENCY, "currency"), (OUTPUT_FX_RATE, "fx"), (OUTPUT_AMOUNT_INR, "inr"),
        )
        if cols[key] is None and label not in headers
    ]
    return list(headers) + extra


def _conversion_report(bills, records):
    """Plain sentences for the upload banner about anything not converted."""
    notes = []
    no_currency = sorted({b.country or "(blank)" for b in bills if b.local_amount is not None and not b.currency})
    if no_currency:
        notes.append(
            "No currency is known for " + ", ".join(no_currency)
            + " — add a Currency column to those rows, or correct the country name."
        )
    no_date = sum(1 for b in bills if b.local_amount is not None and b.currency and not b.bill_date)
    if no_date:
        notes.append(f"{no_date} bill(s) have no readable invoice date, so no rate could be looked up.")
    no_rate = sorted({
        f"{b.currency} on {b.bill_date:%d %b %Y}"
        for b, r in zip(bills, records)
        if b.local_amount is not None and b.currency and b.bill_date and r.fx_rate_to_inr is None
    })
    if no_rate:
        shown = ", ".join(no_rate[:5]) + (f" and {len(no_rate) - 5} more" if len(no_rate) > 5 else "")
        notes.append(f"No exchange rate was available for {shown}.")
    bad_amount = sum(1 for b in bills if b.local_text and b.local_amount is None)
    if bad_amount:
        notes.append(f"{bad_amount} bill(s) have a local amount that could not be read as a number.")
    unconverted = sum(1 for b, r in zip(bills, records) if b.local_amount is not None and r.amount is None)
    if notes and unconverted:
        notes.insert(0, f"{unconverted} bill(s) could not be converted to INR and show no INR amount.")
    return " ".join(notes)


def process_payment_upload(upload, uploaded_file):
    """Load a payment workbook, converting every bill to INR at its invoice-date rate."""
    country_currencies = _country_currency_map()
    with _read_rows(uploaded_file, upload.original_name) as (headers, source_rows):
        if not headers:
            raise ValueError("No column headers were found in the uploaded file.")
        cols = _columns(headers)
        bills = [
            _read_bill(row_number, list(values), headers, cols, country_currencies)
            for row_number, values in enumerate(source_rows, start=2)
            if any(value not in (None, "") for value in values)
        ]

    # Every rate the upload needs, resolved before the transaction opens: the
    # network is never touched while rows are being written.
    quotes = resolve_rates(
        (bill.currency, bill.bill_date) for bill in bills if bill.local_amount is not None
    )
    records = [_build_record(upload, bill, headers, cols, quotes) for bill in bills]

    with transaction.atomic():
        PaymentRecord.objects.bulk_create(records, batch_size=_BATCH_SIZE)

    output_headers = _output_headers(headers, cols)
    upload.status = PaymentUpload.Status.COMPLETED
    upload.total_rows = len(records)
    upload.headers = output_headers
    upload.detected_columns = len(output_headers)
    upload.message = _conversion_report(bills, records)
    upload.save(update_fields=["status", "total_rows", "headers", "detected_columns", "message"])
    return upload
