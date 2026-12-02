"""One definition of a valid Subsidiary Logistics row.

The upload preview, the upload save and the Records edit modal all accept the
same nine fields. They used to validate them three separate ways, and the save
trusted the browser's own "valid" flag. Every path now goes through
`clean_row`, so a row the preview rejects can never be saved by another route.

Limits (field lengths, max_digits) come from the model fields themselves, so a
figure too large for its column is reported against that field instead of
failing the whole save with a database error.
"""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError

from ..models import WH_3PL, WH_OWN, SubLogisticEntry

BLANKS = ("", "-", "—")
# Money columns are DecimalField(max_digits=12, decimal_places=2).
CENTS = Decimal("0.01")
MONEY_LIMIT = Decimal("9999999999.99")
DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%y", "%d/%m/%y")

# (field, label) in upload-template order. Required money first, then optional.
TEXT_FIELDS = (("subsidiary_name", "Subsidiary"), ("country", "Country"))
MONEY_FIELDS = (
    ("total_sales", "Total sales"),
    ("import_cha_cost", "Import CHA cost"),
    ("ob_logistics_cost", "OB logistics cost"),
    ("wh_cost", "Warehouse cost"),
    ("inventory_value", "Inventory"),
)
REQUIRED_MESSAGES = {
    "country": "Country is required.",
    "total_sales": "Total sales is required.",
    "period_date": "A valid date is required (DD-MM-YYYY).",
}
FIELDS = ([f for f, _ in TEXT_FIELDS] + [f for f, _ in MONEY_FIELDS]
          + ["wh_type", "period_date"])

_WH_TYPE_LOOKUP = {"own": WH_OWN, "3pl": WH_3PL, "third party": WH_3PL,
                   "3-pl": WH_3PL}


def _text(raw):
    return "" if raw is None else str(raw).strip()


def parse_dec(raw):
    """(value, ok). Blank -> (None, True); unreadable -> (None, False).

    Rounded to the column's two decimal places, as the database always did on
    save. Excel stores a typed 0.41 as the float 0.41000000000000003, and
    without rounding first that reads as 17 digits and fails the max_digits
    check on a perfectly ordinary figure.
    """
    text = _text(raw)
    if text in BLANKS:
        return None, True
    try:
        value = Decimal(text.replace(",", ""))
        if not value.is_finite():
            return None, False
        return value.quantize(CENTS, rounding=ROUND_HALF_UP), True
    except InvalidOperation:
        return None, False


def parse_date(raw):
    if raw is None:
        return None
    if hasattr(raw, "date"):          # openpyxl datetime cell
        return raw.date()
    text = _text(raw)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_wh_type(raw):
    """(value, error). Blank is allowed; anything unrecognised is rejected."""
    text = _text(raw)
    if not text:
        return None, None
    hit = _WH_TYPE_LOOKUP.get(text.lower())
    if hit:
        return hit, None
    return None, 'WH type must be "Own" or "3PL"'


def _model_check(field, value):
    """The model field's own limits (length, max_digits), or None if fine."""
    if value is None:
        return None
    try:
        SubLogisticEntry._meta.get_field(field).run_validators(value)
    except ValidationError as exc:
        return exc.messages[0]
    return None


def _parse_fields(raw):
    """(cleaned, errors) from parsing alone — no required or limit checks."""
    cleaned, errors = {}, {}
    for field, _label in TEXT_FIELDS:
        cleaned[field] = _text(raw.get(field)) or None

    for field, label in MONEY_FIELDS:
        cleaned[field], ok = parse_dec(raw.get(field))
        if not ok:
            errors[field] = "{} must be a number.".format(label)
        elif cleaned[field] is not None and abs(cleaned[field]) > MONEY_LIMIT:
            errors[field] = ("{} is too large: {} (the most this column holds "
                             "is 9,999,999,999.99).").format(label, cleaned[field])

    cleaned["wh_type"], wh_err = parse_wh_type(raw.get("wh_type"))
    if wh_err:
        errors["wh_type"] = wh_err

    cleaned["period_date"] = parse_date(raw.get("period_date"))
    return cleaned, errors


def clean_row(raw):
    """Validate one row given as {field: raw value}.

    Returns (cleaned, errors): `cleaned` holds model-ready values for every
    field in FIELDS, `errors` maps field -> message and is empty when valid.
    Each field reports its first problem only: unreadable, then missing,
    then over the column's limits.
    """
    cleaned, errors = _parse_fields(raw)

    for field, message in REQUIRED_MESSAGES.items():
        if field not in errors and cleaned[field] is None:
            errors[field] = message

    for field in FIELDS:
        message = None if field in errors else _model_check(field, cleaned[field])
        if message:
            errors[field] = message

    return cleaned, errors


def to_json(cleaned):
    """Cleaned values as the strings the upload preview round-trips."""
    out = {}
    for field in FIELDS:
        value = cleaned.get(field)
        if value is None:
            out[field] = ""
        elif field == "period_date":
            out[field] = value.strftime("%Y-%m-%d")
        else:
            out[field] = str(value)
    return out
