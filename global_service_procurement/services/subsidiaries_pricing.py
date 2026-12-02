"""
Global Service Procurement — the purchase registers' derived columns
─────────────────────────────────────────────────────────────────────────────
Seven columns of the Subsidiaries sheet — and the same seven on the Domestic
sheet — are arithmetic on the others, so they are worked out here rather than
typed:

    Total Order Value        = Order Qty         × Negotiate Rate
    Initial Rate (INR)       = Initial Rate      × Exch. Rate
    Negotiate Rate (INR)     = Negotiate Rate    × Exch. Rate
    Total Order Value (INR)  = Total Order Value × Exch. Rate
    Saving/Unit (INR)        = Initial Rate (INR) − Negotiate Rate (INR)
    Total Saving (INR)       = Saving/Unit (INR)  × Order Qty
    Saving in %              = Total Saving (INR) ÷ Total Order Value (INR) × 100

Saving/Unit (INR) is already in rupees, so Total Saving multiplies it by the
quantity, not by the rate again — the sheet's own sample row bears that out
(13.86 × 5,000 = 69,300). Saving in % is stored ×100, as the column always
has been (14.00 means 14 %), which is what the grid and dashboards expect.

A result whose inputs are missing is left empty (NULL) rather than 0: an
unknown saving is not a zero saving, and the dashboard totals must not be
told otherwise. Total Order Value is the exception — when Order Qty or
Negotiate Rate is blank, the figure the row already carries is kept, because
plenty of older rows have a value and no breakdown behind it.

Month is filled in from the PO Date ("May-26") whenever it is left blank.

DOMESTIC
The Domestic sheet spells one column differently (Negotiate Rate in INR) and
does not fetch rates: its Exch. Rate is typed, and taken as 1 when the
Currency is INR and the rate is blank. See apply_to_domestic.

EXCH. RATE
Looked up for the row's Currency on its PO Date — services/exchange_rates.py.
INR is always 1. The lookup is made when a row is first saved and again
whenever its Currency or PO Date changes; a rate typed by hand with neither
changed is respected, which is the way round an outage of the rates service.
When the lookup has nothing to offer, whatever rate the row already carries
is kept. A row with no rate at all keeps whatever INR figures it already
carries (see apply_to_instance).
"""
from decimal import Decimal, InvalidOperation

from . import exchange_rates

AMOUNT_Q = Decimal("0.0001")
PERCENT_Q = Decimal("0.000001")
HUNDRED = Decimal("100")

INPUT_FIELDS = ("order_qty", "exch_rate", "initial_rate", "negotiate_rate")
DERIVED_FIELDS = ("total_order_value", "initial_rate_inr", "negotiate_rate_inr",
                  "total_order_value_inr", "saving_per_unit_inr",
                  "total_saving_inr", "saving_in_percent")

# Where the Domestic sheet's name for a column differs from the Subsidiaries
# one. Everything else is spelled the same on both.
DOMESTIC_NEGOTIATE_INR = "negotiate_rate_in_inr"


def _dec(value):
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def stored_rate(rate):
    """A fetched rate at the precision Exch. Rate is stored with (4 dp), so a
    row's figures are worked out from exactly the rate it will carry."""
    return None if rate is None else Decimal(rate).quantize(AMOUNT_Q)


def _mul(a, b):
    return None if a is None or b is None else (a * b).quantize(AMOUNT_Q)


def month_text(day):
    """A PO Date as the sheets write the Month column: 2026-05-05 -> "May-26"."""
    return day.strftime("%b-%y") if day else ""


def fill_month(values):
    """Set ``values["month"]`` from the PO Date when it is blank. In place."""
    if not str(values.get("month") or "").strip() and values.get("po_date"):
        values["month"] = month_text(values["po_date"])


def order_value(values):
    """Order Qty × Negotiate Rate — or, when either is blank, the Total Order
    Value the row already carries."""
    qty = _dec(values.get("order_qty"))
    negotiated = _dec(values.get("negotiate_rate"))
    if qty is None or negotiated is None:
        return _dec(values.get("total_order_value"))
    return (qty * negotiated).quantize(AMOUNT_Q)


def derive(values, negotiate_inr_field="negotiate_rate_inr"):
    """
    ``{derived field: Decimal or None}`` from a mapping of the inputs.

    Pure arithmetic — no lookups — so the upload preview, a save and the
    tests all get the same answer from the same numbers.
    ``negotiate_inr_field`` names that column as the register spells it.
    """
    qty = _dec(values.get("order_qty"))
    rate = _dec(values.get("exch_rate"))
    initial = _dec(values.get("initial_rate"))
    negotiated = _dec(values.get("negotiate_rate"))
    total = order_value(values)

    initial_inr = _mul(initial, rate)
    negotiate_inr = _mul(negotiated, rate)
    order_value_inr = _mul(total, rate)

    per_unit = (None if initial_inr is None or negotiate_inr is None
                else (initial_inr - negotiate_inr).quantize(AMOUNT_Q))
    total_saving = _mul(per_unit, qty)

    percent = None
    if total_saving is not None and order_value_inr:
        percent = (total_saving / order_value_inr * HUNDRED).quantize(PERCENT_Q)

    return {
        "total_order_value": total,
        "initial_rate_inr": initial_inr,
        negotiate_inr_field: negotiate_inr,
        "total_order_value_inr": order_value_inr,
        "saving_per_unit_inr": per_unit,
        "total_saving_inr": total_saving,
        "saving_in_percent": percent,
    }


def apply_to_instance(instance, loaded=None):
    """
    Resolve the rate and fill the derived columns on a model instance, in
    place. Called from GspSubsidiariesPurchase.save().

    ``loaded`` is the (currency, po_date) the instance was read with, or None
    for a new row.
    """
    instance.currency = exchange_rates.normalise_code(instance.currency)

    if instance.currency == exchange_rates.BASE_CURRENCY:
        instance.exch_rate = Decimal("1")
    elif instance.currency and instance.po_date:
        stale = (loaded is None
                 or instance.exch_rate is None
                 or loaded != (instance.currency, instance.po_date))
        if stale:
            rate = exchange_rates.rate_for(instance.currency, instance.po_date)
            if rate is not None:
                instance.exch_rate = stored_rate(rate)

    apply_derived(instance)


def apply_derived(instance, negotiate_inr_field="negotiate_rate_inr"):
    """Month, Total Order Value and — given a rate — the INR columns."""
    if not instance.month and instance.po_date:
        instance.month = month_text(instance.po_date)
    # Needs no rate, so it is worked out either way.
    instance.total_order_value = order_value(instance.__dict__)

    # No rate, nothing in INR can be worked out — and a row uploaded before
    # these columns were calculated may still carry the sheet's own INR
    # figures. Those are left exactly as they are rather than blanked, so
    # editing an old row's vendor name does not take it out of the dashboard
    # totals. Once the row has a rate, every derived column follows it.
    if instance.exch_rate is None:
        return
    for field, value in derive(instance.__dict__, negotiate_inr_field).items():
        setattr(instance, field, value)


def _domestic_rate(currency, rate):
    """A Domestic row's Exch. Rate: as typed, or 1 for a blank INR one."""
    if rate is None and exchange_rates.normalise_code(currency) == exchange_rates.BASE_CURRENCY:
        return Decimal("1")
    return rate


def apply_to_domestic(instance):
    """
    Fill the derived columns on a Domestic Purchase row, in place. Called
    from GspDomesticPurchase.save().

    No rate is fetched — the Domestic sheet's rate is typed — so the only
    rate rule is that a blank one on an INR row is 1.
    """
    instance.exch_rate = _domestic_rate(instance.currency, instance.exch_rate)
    apply_derived(instance, DOMESTIC_NEGOTIATE_INR)


def enrich_domestic_upload(parsed):
    """
    The Domestic upload's ``enrich`` hook: the same rules as a save, so the
    preview shows the figures that will be stored. A row with no rate keeps
    whatever INR figures the sheet gives it.
    """
    for row in parsed:
        values = row["values"]
        fill_month(values)
        values["exch_rate"] = _domestic_rate(values.get("currency"),
                                             values.get("exch_rate"))
        if values["exch_rate"] is None:
            values["total_order_value"] = order_value(values)
        else:
            values.update(derive(values, DOMESTIC_NEGOTIATE_INR))


def _rate_pairs(parsed):
    """Normalise every row's Currency, and collect the (currency, PO Date)
    pairs worth fetching a rate for — rows already in error are not."""
    pairs = set()
    for row in parsed:
        values = row["values"]
        values["currency"] = exchange_rates.normalise_code(values.get("currency"))
        if not row["errors"] and values["currency"] and values.get("po_date"):
            pairs.add((values["currency"], values["po_date"]))
    return pairs


def _no_rate_error(code, po_date):
    if po_date:
        return ("Exch. Rate: no rate could be fetched for {} on {} and the "
                "sheet gives none — fill in Exch. Rate or check the PO Date"
                .format(code, po_date.strftime("%d-%m-%Y")))
    return ("PO Date is needed to fetch the {} exchange rate (or fill "
            "in Exch. Rate)".format(code))


def _apply_rate(row, rates):
    """Put the fetched rate on one row, or refuse the row when it has none."""
    values = row["values"]
    code = values["currency"]
    if row["errors"] or not code:
        return
    fetched = (Decimal("1") if code == exchange_rates.BASE_CURRENCY
               else rates.get((code, values.get("po_date"))))
    if fetched is not None:
        values["exch_rate"] = stored_rate(fetched)
    elif values.get("exch_rate") is None:
        row["errors"].append(_no_rate_error(code, values.get("po_date")))


def enrich_upload(parsed):
    """
    The Subsidiaries upload's ``enrich`` hook: resolve every row's rate in
    one batch and work out its derived columns, so the preview shows the
    figures that will be stored.

    The fetched rate replaces the sheet's Exch. Rate; the sheet's is used only
    when no rate can be fetched. A foreign-currency row left with no rate at
    all is refused, because every INR figure on it — and its share of the
    dashboard totals — would be blank.
    """
    pairs = _rate_pairs(parsed)
    rates = exchange_rates.rates_for(pairs) if pairs else {}
    for row in parsed:
        _apply_rate(row, rates)
        fill_month(row["values"])
        row["values"].update(derive(row["values"]))
