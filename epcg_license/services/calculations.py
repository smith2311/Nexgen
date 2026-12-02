"""Part I — the import duty and export obligation calculation.

One pure function, `compute`, taking plain numbers and returning plain numbers.
It touches no models, so the arithmetic can be checked against a sample row
without a database, and the Stage 4 screen can call it on every keystroke to
show live figures before anything is saved.

═══════════════════════════════════════════════════════════════════════════════
TWO THINGS THE BRIEF LEAVES AMBIGUOUS, AND WHAT THIS DOES ABOUT THEM
═══════════════════════════════════════════════════════════════════════════════

1. "Freight = CIF-base x Freight %"

   Taken literally this is circular: CIF is defined two lines later as
   FOB + Freight + Insurance, so Freight cannot be a percentage of CIF. The
   base is FOB — that is the standard customs build-up (FOB -> +freight
   -> +insurance -> CIF) and the only reading under which the brief's own CIF
   formula works. `freight_basis` is a parameter rather than a hard-coded
   choice so that if the business confirms a different base, it changes in one
   place and the tests move with it.

2. The export obligation multiplier

   The brief says 6x and asks for it to be confirmed. It is a parameter with a
   6 default, and EPCGPartI stores the multiplier used on each row, so a
   licence filed at 6x keeps reporting 6x after the default changes.

NOT YET VERIFIED AGAINST THE SOURCE WORKBOOK
   The brief says to cross-check every formula against the sample row in
   `EPCG_3.xlsx > PArt I` before shipping. That workbook is not in the
   repository, so this implements the formulas exactly as the brief states
   them and no further. `verify_against_sample` exists to run that check the
   moment the file is supplied — feed it the sample row and it will report
   which lines disagree rather than anyone eyeballing thirteen figures.
"""
from decimal import Decimal, InvalidOperation

# Money is rounded once, at the end of each line, to 2 dp — the precision the
# duty is actually paid at. Intermediate values stay exact: rounding the CIF
# before multiplying it by the BCD rate would put the error into the duty.
MONEY_DP = Decimal("0.01")

# Percentages arrive as "7.5" meaning 7.5%, which is how they are typed on the
# form and how they read in the workbook.
HUNDRED = Decimal("100")

DEFAULT_EXPORT_OBLIGATION_MULTIPLIER = Decimal("6")

# The base that freight and insurance percentages apply to. See note 1 above.
BASIS_FOB = "fob"


def D(value, default=Decimal("0")):
    """Decimal from anything the form or the API might hand over.

    Blank inputs are zero rather than an error: a user part-way through Stage 4
    has most of these empty, and the live preview must still render.
    """
    if value is None or value == "":
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default


def _money(value):
    return value.quantize(MONEY_DP)


def _pct_of(base, percent):
    return base * D(percent) / HUNDRED


def compute(
    fob_value_fc,
    freight_percent=0,
    insurance_percent=0,
    exchange_rate_import=0,
    bcd_percent=0,
    sws_percent=0,
    edu_cess_percent=0,
    igst_percent=0,
    exchange_rate_export=0,
    export_obligation_multiplier=None,
    freight_basis=BASIS_FOB,
):
    """Every derived Part I figure, in the order the form shows them.

    `fob_value_fc` is the sum of Total Value in FC across the Part B capital
    goods rows — the foreign-currency value of the goods before freight and
    insurance. Everything from Assessable Value down is in INR.

    Returns a dict of Decimals, with None for anything not yet knowable rather
    than a zero standing in for it. An unfinished form is the normal state of
    this screen, so a missing rate has to degrade honestly: without the import
    exchange rate the entire rupee chain is None, and without the export rate
    only the obligation in foreign currency is.
    """
    multiplier = (D(export_obligation_multiplier)
                  if export_obligation_multiplier not in (None, "")
                  else DEFAULT_EXPORT_OBLIGATION_MULTIPLIER)

    fob = D(fob_value_fc)
    rate_import = D(exchange_rate_import)
    rate_export = D(exchange_rate_export)

    # ── CIF build-up, in foreign currency ───────────────────────────────────
    basis = fob if freight_basis == BASIS_FOB else fob
    freight = _pct_of(basis, freight_percent)
    insurance = _pct_of(basis, insurance_percent)
    cif = fob + freight + insurance

    # ── landed value and duties, in INR ─────────────────────────────────────
    #
    # Everything below this line is denominated in rupees, and the only way to
    # get there from a foreign-currency CIF is the import exchange rate. Without
    # it the whole rupee chain is UNKNOWN, not zero.
    #
    # That distinction matters more here than anywhere else in the module. A
    # half-filled Stage 4 form that reports "Total Duty Saved  0.00" reads as
    # "this import attracts no duty" — a statement about the goods — when all
    # it means is that nobody has typed the exchange rate yet. The figure is
    # filed against a licence, so it says nothing rather than something false.
    if not rate_import:
        return {
            "fob_value_fc": _money(fob),
            "freight_value": _money(freight),
            "insurance_value": _money(insurance),
            # CIF is in foreign currency and needs no rate, so it still stands.
            "cif_value": _money(cif),
            "assessable_value": None,
            "bcd_value": None,
            "sws_value": None,
            "edu_cess_value": None,
            "igst_value": None,
            "duty_saved_inr": None,
            "duty_saved_fc": None,
            "export_obligation_inr": None,
            "export_obligation_fc": None,
            "export_obligation_multiplier": multiplier,
        }

    assessable = cif * rate_import
    bcd = _pct_of(assessable, bcd_percent)
    # SWS is a surcharge ON the basic duty, not on the assessable value.
    sws = _pct_of(bcd, sws_percent)
    # Education cess sits on the duty already charged, so both BCD and SWS.
    edu_cess = _pct_of(bcd + sws, edu_cess_percent)
    # IGST is charged on the assessable value plus every duty above it.
    igst = _pct_of(assessable + bcd + sws + edu_cess, igst_percent)

    duty_saved_inr = bcd + sws + edu_cess + igst
    export_obligation_inr = duty_saved_inr * multiplier

    # ── back to foreign currency ────────────────────────────────────────────
    # Two different rates on purpose: duty saved is converted at the import
    # rate it was assessed at, the obligation at the export rate it will be
    # discharged at. A single rate for both would misstate the obligation.
    duty_saved_fc = duty_saved_inr / rate_import
    export_obligation_fc = ((export_obligation_inr / rate_export)
                            if rate_export else None)

    return {
        "fob_value_fc": _money(fob),
        "freight_value": _money(freight),
        "insurance_value": _money(insurance),
        "cif_value": _money(cif),
        "assessable_value": _money(assessable),
        "bcd_value": _money(bcd),
        "sws_value": _money(sws),
        "edu_cess_value": _money(edu_cess),
        "igst_value": _money(igst),
        "duty_saved_inr": _money(duty_saved_inr),
        "duty_saved_fc": _money(duty_saved_fc),
        "export_obligation_inr": _money(export_obligation_inr),
        "export_obligation_fc": (_money(export_obligation_fc)
                                 if export_obligation_fc is not None else None),
        "export_obligation_multiplier": multiplier,
    }


def fob_from_capital_goods(rows):
    """Sum Total Value in FC across the Part B rows.

    Reads the stored total rather than recomputing quantity x price, because
    the stored figure is what the supplier quoted and what the licence is
    applied for; a row where the two disagree is a data question, not something
    to paper over silently here.
    """
    total = Decimal("0")
    for row in rows:
        value = getattr(row, "total_value_in_fc", None)
        if value is None and isinstance(row, dict):
            value = row.get("total_value_in_fc")
        total += D(value)
    return total


def compute_for_part_i(part_i, capital_goods=None):
    """`compute` driven from an EPCGPartI instance and its request's Part B."""
    rows = (capital_goods if capital_goods is not None
            else part_i.request.capital_goods.all())
    return compute(
        fob_value_fc=fob_from_capital_goods(rows),
        freight_percent=part_i.freight_percent,
        insurance_percent=part_i.insurance_percent,
        exchange_rate_import=part_i.exchange_rate_import,
        bcd_percent=part_i.bcd_percent,
        sws_percent=part_i.sws_percent,
        edu_cess_percent=part_i.edu_cess_percent,
        igst_percent=part_i.igst_percent,
        exchange_rate_export=part_i.exchange_rate_export,
        export_obligation_multiplier=part_i.export_obligation_multiplier,
    )


def apply_to_part_i(part_i, capital_goods=None):
    """Write the derived figures onto the instance. Does not save."""
    result = compute_for_part_i(part_i, capital_goods)
    for field, value in result.items():
        if field == "export_obligation_multiplier":
            continue
        setattr(part_i, field, value)
    return result


# ═════════════════════════════════════════════════════════════════════════════
# SAMPLE-ROW VERIFICATION
# ═════════════════════════════════════════════════════════════════════════════

def verify_against_sample(sample, tolerance=Decimal("0.01")):
    """Check `compute` against one row of `EPCG_3.xlsx > PArt I`.

    `sample` is a dict carrying both the inputs and the workbook's own expected
    outputs under the keys `compute` returns. Returns (ok, mismatches), where
    each mismatch is (field, expected, actual, difference).

    This exists because the brief requires the formulas to be validated against
    the workbook before shipping and the workbook is not in the repository.
    When it arrives, load the sample row into this and the check is one call
    instead of a manual comparison of thirteen figures.
    """
    actual = compute(
        fob_value_fc=sample.get("fob_value_fc"),
        freight_percent=sample.get("freight_percent"),
        insurance_percent=sample.get("insurance_percent"),
        exchange_rate_import=sample.get("exchange_rate_import"),
        bcd_percent=sample.get("bcd_percent"),
        sws_percent=sample.get("sws_percent"),
        edu_cess_percent=sample.get("edu_cess_percent"),
        igst_percent=sample.get("igst_percent"),
        exchange_rate_export=sample.get("exchange_rate_export"),
        export_obligation_multiplier=sample.get("export_obligation_multiplier"),
    )

    mismatches = []
    for field, expected in sample.items():
        if field not in actual or expected in (None, ""):
            continue
        got = actual[field]
        if got is None:
            mismatches.append((field, expected, None, None))
            continue
        diff = abs(D(expected) - got)
        if diff > tolerance:
            mismatches.append((field, D(expected), got, diff))

    return (not mismatches), mismatches


# ═════════════════════════════════════════════════════════════════════════════
# PART I — PER-MACHINE CALCULATION  (the "Part I" sheet of Format.xlsx)
# ═════════════════════════════════════════════════════════════════════════════
#
# The GST team's register calculates every machine on its own row, with its own
# rates, and totals the rows at the foot — not one calculation on the summed
# FOB as `compute` above does. Three things differ from `compute`, each taken
# straight from the workbook's formulas rather than from the earlier brief:
#
#   1. Freight % and Insurance % are DECIMAL FACTORS, not percentages:
#      the sheet has `=O3*AB3` with AB3 = 0.2, so 0.2 means 20%. BCD, SWS and
#      IGST stay true percentages (`=AH3*AI3%` with AI3 = 7.5).
#
#   2. Duty saved in FC is converted at the EXPORT rate (column AS), because
#      that is the currency the obligation is discharged in.
#
#   3. There is no education cess column.

# What a new row starts with. Exchange rates have no default: a stale rate
# would file a wrong duty with nobody having typed it.
PART_I_ROW_DEFAULTS = {
    "freight_percent": Decimal("0.20"),
    "insurance_percent": Decimal("0.000148"),
    "bcd_percent": Decimal("7.5"),
    "sws_percent": Decimal("10"),
    "igst_percent": Decimal("18"),
}

# Derived columns of one Part I row, in sheet order. The keys are the model
# field names on EPCGPartIItem and the keys the screen paints from.
PART_I_ROW_OUTPUTS = (
    "freight_value", "insurance_value", "cif_value", "assessable_value",
    "bcd_value", "sws_value", "igst_value", "duty_saved_inr", "duty_saved_fc",
    "export_obligation_inr", "export_obligation_fc",
)


def compute_row(
    price_in_fc,
    freight_percent=0,
    insurance_percent=0,
    exchange_rate_import=0,
    bcd_percent=0,
    sws_percent=0,
    igst_percent=0,
    exchange_rate_export=0,
    export_obligation_multiplier=None,
):
    """One machine's duty and export obligation, exactly as the sheet does it.

    Same contract as `compute`: Decimals out, None for anything that cannot be
    known yet. Without the import rate there is no rupee figure at all; without
    the export rate only the two foreign-currency results are unknown.
    """
    multiplier = (D(export_obligation_multiplier)
                  if export_obligation_multiplier not in (None, "")
                  else DEFAULT_EXPORT_OBLIGATION_MULTIPLIER)

    price = D(price_in_fc)
    rate_import = D(exchange_rate_import)
    rate_export = D(exchange_rate_export)

    freight = price * D(freight_percent)          # factor, not %
    insurance = price * D(insurance_percent)      # factor, not %
    cif = price + freight + insurance

    out = dict.fromkeys(PART_I_ROW_OUTPUTS)
    out.update(freight_value=_money(freight),
               insurance_value=_money(insurance),
               cif_value=_money(cif))
    if not rate_import:
        return out

    assessable = cif * rate_import
    bcd = _pct_of(assessable, bcd_percent)
    sws = _pct_of(bcd, sws_percent)
    igst = _pct_of(assessable + bcd + sws, igst_percent)
    duty_saved_inr = bcd + sws + igst

    out.update(assessable_value=_money(assessable),
               bcd_value=_money(bcd),
               sws_value=_money(sws),
               igst_value=_money(igst),
               duty_saved_inr=_money(duty_saved_inr),
               export_obligation_inr=_money(duty_saved_inr * multiplier))

    if rate_export:
        duty_saved_fc = duty_saved_inr / rate_export
        out.update(duty_saved_fc=_money(duty_saved_fc),
                   export_obligation_fc=_money(duty_saved_fc * multiplier))
    return out


def compute_item(item):
    """`compute_row` driven from an EPCGPartIItem or a dict of the same keys."""
    def get(name):
        if isinstance(item, dict):
            return item.get(name)
        return getattr(item, name, None)

    return compute_row(
        price_in_fc=get("price_in_fc"),
        freight_percent=get("freight_percent"),
        insurance_percent=get("insurance_percent"),
        exchange_rate_import=get("exchange_rate_import"),
        bcd_percent=get("bcd_percent"),
        sws_percent=get("sws_percent"),
        igst_percent=get("igst_percent"),
        exchange_rate_export=get("exchange_rate_export"),
        export_obligation_multiplier=get("export_obligation_multiplier"),
    )


# Columns the TOTAL row sums, inputs as well as results.
PART_I_TOTAL_KEYS = ("quantity", "price_in_fc") + PART_I_ROW_OUTPUTS


def total_rows(rows):
    """The TOTAL row: each column summed over the rows that have a figure.

    A column where no row is known yet stays None, so a sheet with no exchange
    rate typed shows "—" at the foot rather than a confident 0.00.
    """
    totals = {}
    for key in PART_I_TOTAL_KEYS:
        known = [D(r.get(key)) for r in rows if r.get(key) not in (None, "")]
        totals[key] = _money(sum(known, Decimal("0"))) if known else None
    return totals
