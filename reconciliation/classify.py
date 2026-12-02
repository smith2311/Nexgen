"""
reconciliation/classify.py — the reason-remark rules.
=============================================================================
Works out where a document lives (``Presence`` — the G/E/W map), how far its
three copies disagree (``MaxGap``), and then which bucket it belongs in: a
Segment, a GSTR-1 section and the Reason Remark a filing team actually reads.

── Everything compares TAXABLE value ───────────────────────────────────────
Document value includes tax and other charges, and the three sources do not
always break those down the same way, so comparing document values reports
disagreements that are not disagreements. Checked against the real 10,424-row
export: 234 ZFC challans differ by thousands on document value and match **to
the paisa** on taxable value. Every source that carries a document value in
that file also carries a taxable value, so there is nothing to fall back to and
no reason to.

This is also why the portal's own ``GstVsEwbSection = EwbMismatched`` verdict
is no longer taken at face value: its reason string is literally
``Document Value = N`` — it is a document-value comparison, which is exactly
the comparison we no longer make. The portal's *date* mismatch verdict is kept,
because a date is a date.

── Order matters ───────────────────────────────────────────────────────────
Rules are evaluated most-specific first, so a generic condition can never
overwrite a document-type rule:

  1. Facts — Presence and MaxGap, always, for every row.
  2. A classification pinned by hand.
  3. Exceptions that are not about amounts: cancellations, a document filed
     nowhere, Part-B never updated.
  4. **Document-type rules** — ZCPU, ZSCE, ZSP.
  5. Source availability — is a mandatory source missing?
  6. The three-way taxable comparison, with a Rs 10 tolerance.
  7. Everything else: challans, e-way-bill-only documents, services, scrap,
     consignment, low-value invoices, notes and exports.

── Presence needs source evidence ───────────────────────────────────────────
The hub can copy a taxable value into a source column even when that source
does not hold the document. Presence is therefore deliberately strict: GST
requires its document date; E-Invoice requires its date and a non-pending
status; E-Way Bill requires its date, number and a non-pending status. A
cancelled e-way bill is not present either — it stays on the row, but nothing
reconciles or totals against it. One explicit invoice exception applies when
at least one GST/E-Invoice source is evidenced and all three supplied taxable
amounts agree within Rs 10: it is included in All Field Ok, while its missing
EWB document evidence remains disclosed in the drill-down.

── E-invoices with no GSTR-1 entry ─────────────────────────────────────────
One is a cancelled invoice only when an equal-and-opposite e-invoice for the
same buyer reverses it. The hub never reports an IRP cancellation, so the
pairing is the only evidence, and it is cross-row: ``einv_netting`` works it
out over a batch and ``classify_values(netted=...)`` takes the answer. Without
that answer a row is treated as unpaired — an exception, never hidden.

── The vocabulary ──────────────────────────────────────────────────────────
A row that reconciles cleanly is labelled by the most specific rule that
applies to it: the named document-type rules use their own wording, a row
covered by the billing-type master uses that master's Final Remark, and
anything else is plain ``OK``. A row whose applicable sources disagree by more
than the tolerance is ``Amount Mismatch``.

The Segment / GSTR-1 vocabulary (B2B, B2CL, B2CL_CDNUR, B2CS, CDNR, DDNR,
WOPAY, WPAY, ITC_Rev, CONSG, JOBWORK, LBT, INVOICE CANCELLED,
WOPAY-INVOICE CANCELLED) comes from the source workbook's own Dashboard pivot:

* **WPAY / WOPAY** — ``GstTransactionType`` EXPWP / EXPWOP.
* **B2B** — includes SEZWP and SEZWOP invoices sold to SEZ customers, in every
  vertical, as GSTR-1 files them. Their original transaction code and tax
  amounts are retained. ``sez.impact`` measures the move before a re-run.
* **B2CL vs B2CS** — an inter-state B2C invoice whose *invoice* value is above
  Rs 1,00,000 is B2CL (Notification 12/2024-CT, from Aug-2024; it was taxable
  value above Rs 2,50,000 before). ``RECON_B2CL_INVOICE_THRESHOLD`` in
  settings overrides the figure.
* **CDNR / DDNR** — a credit or debit note against a registered counterparty.
  Against an unregistered one it goes to B2CL_CDNUR regardless.
* **CONSG** — ZCFU (Consignment Fill-Up) or ZCPU (Consignment Pick-Up).
* ZSTI, ZSFC, ZSD and ZFC have no distinct bucket in the source pivot's
  vocabulary and fall through to LBT. Worth checking against your SAP config.
"""
import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from django.conf import settings

from . import schema

# The nationwide e-way bill threshold. Below this a supply invoice simply does
# not need one, so its absence is not a gap.
EWB_THRESHOLD = Decimal("50000")

# An inter-state B2C supply whose INVOICE value is above this is B2CL rather
# than B2CS. Settings can move it without a code change.
B2CL_INVOICE_THRESHOLD = Decimal("100000")

# How far the applicable sources may disagree before it is a mismatch rather
# than rounding. Rupees, on taxable value.
AMOUNT_TOLERANCE = Decimal("10")

ZERO = Decimal("0")
_HALF_A_UNIT = Decimal("0.00005")  # half the last stored decimal place

# ── the remark vocabulary ────────────────────────────────────────────────────
OK = "All Field Ok"
AMOUNT_MISMATCH = "Amount Mismatch"
UNCLASSIFIED = "Unclassified - review"
# "Billed or issued, e-way bill not raised". It says the fact — the e-way bill
# is missing — rather than guessing at the state of the goods, which is all
# "Dispatched Pending" ever did, and it is the wording ZCPU already used. One
# remark for every billing type; there is no per-type "pending" wording any
# more. A billing-type master row may still set `pending_remark` to override
# it, but nothing does and nothing needs to.
EWB_NOT_GENERATED = "EWB not generated"

# Filing-team wording for an absent e-way bill that is actually not required.
# These are distinct from a fully filed/matched row and from a dispatch whose
# e-way bill is still pending. Keep the spelling supplied on the feedback file.
EWB_LOW_VALUE = "All Field Ok-EWB-NA(<50K)"
EWB_SERVICES = "All Field Ok-EWB-NA(Services)"
EWB_CREDIT_NOTE = "All Field Ok-EWB-NA-CN"
EWB_CONSIGNMENT = "All Field Ok-EWB-NA(Consign.)"
EWB_WITHIN_PREMISES = "All Field Ok-EWB-NA(Within Premises)"
B2CS_INVOICE_NA = "INV-NA-B2CS-EWB-NA-B2CS"
B2CS_CREDIT_NOTE_NA = "INV-NA-B2CS-EWB-NA-CN"

# The feedback identifies these ZF2 documents individually, but their source
# columns contain only the generic B2B marker. A code-wide ZF2 exemption would
# incorrectly accept unrelated invoices missing an EWB or E-Invoice.
_ZF2_CONSIGNMENT_DOCUMENTS = {
    ("24AAACI5124Q1ZG", "3026105475"),
    ("06AAACI5124Q1ZE", "3269057797"),
    ("36AAACI5124Q1ZB", "3626101322"),
}
_ZF2_LOW_VALUE_DOCUMENT = ("06AAACI5124Q1ZE", "3269058182")

# Document-type rules name their own outcomes.
ZCPU_EWB_MISSING = EWB_NOT_GENERATED
ZSCE_NO_EWB = "All Field Ok-EWB-NA(Scrap)"
ZSP_EWB_MISSING = "EWAY MISSING - MANDATORY - JOBWORK"
ZSP_ALL_FILED = "All Field Ok-EWB-Jobwork"
ZFC_ITC_REV = "All Field Ok-EWB-ITC_REV"

EINV_ONLY_NETTED = "All Field Ok-EWB-NA(Cancel)"
EINV_ONLY_UNPAIRED = "Missing in GSTR-1 - EINV generated (no reversal found)"
EWB_CANCELLED_SECTION = "EWB CANCELLED"

# ── the three gate-pass buckets ──────────────────────────────────────────────
# Every gate-pass is one Segment ("GATEPASS") but the filing team splits the
# remark three ways, so the summary shows scrap and robot movements on their
# own rows instead of burying them in one lump.
GATEPASS = "GATEPASS"
GATEPASS_ROBOT = "GatePass-Robot"
GATEPASS_SCRAP = "All Field Ok-EWB-Scrap"

# Scrap gate-passes are indistinguishable from the rest in the portal data —
# same OTH transaction type, same 10-digit document-number series, no HSN, no
# custom billing code. The only thing that separates them is who the goods
# went to, so the filing team identifies them by counterparty and so do we.
# Add a name here when a new scrap dealer is onboarded.
SCRAP_GATEPASS_PARTIES = frozenset({
    "tohfa traders",
    "mishkat traders",
    "indian traders",
    "juwairiya enterprises",
})

# Robot placements are raised on their own short document-number series — 1441
# to 1484 in Sep-2026 — while every other gate-pass carries a 10-digit number
# from the 90000104xx-90000107xx range. In that month those 29 rows were the
# only short document numbers in all 9,600 records, so the length test
# separates them cleanly. It is a property of the numbering series, not a
# portal field: if the series ever collides, give the robot rows a billing-type
# master row and let ``rule.reason_remark`` override this instead.
ROBOT_DOCUMENT_NUMBER_DIGITS = 6

HEALTH_OK = "ok"
HEALTH_WARN = "warn"
HEALTH_BAD = "bad"

# The keys classify() decides. Everything else on a record is either from the
# file or audit.
DERIVED_KEYS = ("Presence", "ReasonRemark", "Segment", "Gstr1Section", "Health", "MaxGap")

SOURCES = ("GST", "EINV", "EWB")
SOURCE_LABELS = {"GST": "GSTR-1", "EINV": "E-Invoice", "EWB": "E-Way Bill"}


# ── small helpers ────────────────────────────────────────────────────────────

def _blank(value):
    return value is None or not str(value).strip()


def _text(values, column):
    value = values.get(column)
    return "" if value is None else str(value)


def _eq(value, expected):
    return (value or "").strip().casefold() == expected.casefold()


def _gatepass_remark(ctx):
    """Which of the three gate-pass remarks a Challan files under.

    Scrap is decided by counterparty and robot by the document-number series;
    see ``SCRAP_GATEPASS_PARTIES`` and ``ROBOT_DOCUMENT_NUMBER_DIGITS`` for why
    neither can be read off a portal column. Anything else is a plain
    gate-pass. The Segment and GSTR-1 section are "GATEPASS" either way, so
    this only splits the remark rows beneath them.
    """
    values = ctx.values
    for column in ("EWBBillToTradeName", "EWBBillToLegalName"):
        party = _text(values, column).strip().casefold()
        if party and party in SCRAP_GATEPASS_PARTIES:
            return GATEPASS_SCRAP

    # The importer may land a numeric column as "1441" or "1441.0" depending on
    # whether the source sheet typed it as text; both mean the same document.
    number = _text(values, "DocumentNumber").strip()
    if number.endswith(".0"):
        number = number[:-2]
    if number.isdigit() and len(number) <= ROBOT_DOCUMENT_NUMBER_DIGITS:
        return GATEPASS_ROBOT

    return GATEPASS


def _is_gatepass_shape(ctx):
    """Recognise a gate-pass Challan independently of EWB lifecycle state."""
    return (
        ctx.is_challan
        and not ctx.g
        and not ctx.e
        and _eq(ctx.values.get("EWBTransactionType"), "OTH")
        and _blank(ctx.values.get("EWBCustom1"))
    )


def _first_non_blank(*values):
    for value in values:
        if not _blank(value):
            return str(value).strip()
    return None


def _dec(value):
    """A Decimal, or None. Never raises on a stray string in a numeric column."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return None


def gst_value_nil(values):
    """GSTR-1 carries no value for this document: absent, or zero.

    Judged on ``GSTDocumentValue`` because that is the figure the filing
    summary's GST column adds up — the number a reader sees as 0 is the number
    this tests. ``GSTDocumentTaxableValue`` is a different figure and 770 rows
    disagree with it on whether they are zero, so using it would put a row in
    NAP while the GST column beside it showed a value, or the reverse.
    """
    value = _dec(values.get("GSTDocumentValue"))
    if value is None or not value.is_finite():
        return True
    # Stored at four decimals (NUMERIC(19,4)). Judging the unrounded figure at
    # import and the rounded one on a re-run would leave a 0.00004 row in GST
    # showing 0 until someone re-ran the rules; both now agree on what zero is.
    return abs(value) < _HALF_A_UNIT


# What proves a source holds the document. Dates and identifiers are its own;
# the portal verdict columns are the other two sources' view of it.
_PRESENCE_DATE = {"GST": "GstDocumentDate", "EINV": "EINVDocumentDate",
                  "EWB": "EWBDocumentDate"}
_PRESENCE_IDS = {"GST": ("GSTIrn",), "EINV": ("EINVIrn",), "EWB": ("EwbNumber",)}
_PRESENCE_VALUES = {
    "GST": ("GSTDocumentValue", "GSTDocumentTaxableValue"),
    "EINV": ("EINVDocumentValue", "EINVDocumentTaxableValue"),
    "EWB": ("EWBDocumentValue", "EWBDocumentTaxableValue"),
}
_PRESENCE_VERDICTS = {
    "GST": ("EinvVsGstSection", "EwbVsGstSection"),
    "EINV": ("GstVsEinvSection", "EwbVsEinvSection"),
    "EWB": ("GstVsEwbSection", "EinvVsEwbSection"),
}


def _non_zero(value):
    value = _dec(value)
    return value is not None and value.is_finite() and abs(value) >= _HALF_A_UNIT


def ewb_cancelled(values):
    """The e-way bill on this row was cancelled on the portal.

    ``EWBDocumentStatus`` still says "Completed" for these, so it cannot be
    used; the cancellation reason and the push status are what change.
    """
    return (not _blank(values.get("EWBCancelledReason"))
            or _eq(values.get("EWBPushStatus"), "Cancelled"))


def _has_evidence(values, source):
    if values.get(_PRESENCE_DATE[source]) is not None:
        return True
    if any(not _blank(values.get(column)) for column in _PRESENCE_IDS[source]):
        return True
    if any(_non_zero(values.get(column)) for column in _PRESENCE_VALUES[source]):
        return True
    # "...Matched" / "...Mismatched" mean the portal found it; "NotAvailable"
    # and "NotApplicable" mean it did not.
    return any(_text(values, column).strip().casefold().endswith("matched")
               for column in _PRESENCE_VERDICTS[source])


def source_present(values, source):
    """Whether ``source`` really holds this document. See the module docstring.

    Presence is based on source evidence, never on a populated taxable-value
    placeholder. The hub can copy a value into an EWB column even when no EWB
    exists; counting that value was the reason EWB-NA rows inflated pivots.
    """
    if source == "EWB" and ewb_cancelled(values):
        return False
    if source == "GST":
        return not _blank(values.get("GstDocumentDate"))
    if source == "EINV":
        return (not _blank(values.get("EINVDocumentDate"))
                and not _eq(values.get("EINVDocumentStatus"), "YetNotGenerated"))
    if source == "EWB":
        return (not _blank(values.get("EWBDocumentDate"))
                and not _eq(values.get("EWBDocumentStatus"), "YetNotGenerated")
                and not _blank(values.get("EwbNumber")))
    return False


def three_taxable_amounts_match(values):
    """Whether all supplied GST/E-Invoice/EWB taxable values agree.

    This compares amounts only. It must not be used as proof that an EWB
    document exists; the filing-summary exception below uses it only for the
    explicitly accepted "All Field Ok" amount-match case.
    """
    amounts = [
        _dec(values.get("GSTDocumentTaxableValue")),
        _dec(values.get("EINVDocumentTaxableValue")),
        _dec(values.get("EWBDocumentTaxableValue")),
    ]
    return (all(value is not None for value in amounts)
            and max(amounts) - min(amounts) <= AMOUNT_TOLERANCE)


def b2cl_threshold():
    value = getattr(settings, "RECON_B2CL_INVOICE_THRESHOLD", None)
    return B2CL_INVOICE_THRESHOLD if value is None else Decimal(str(value))


def invoice_value(values):
    """The invoice value GSTR-1 sizes B2CL on: GST's, else the IRP's, else EWB's."""
    for column in ("GSTDocumentValue", "EINVDocumentValue", "EWBDocumentValue"):
        value = _dec(values.get(column))
        if value is not None and value.is_finite():
            return value
    return ZERO


def _below_ewb_threshold(values):
    """The e-way bill threshold uses consignment/invoice value including tax.

    Taxable value is the right figure for matching the three sources, but it
    can be below Rs 50,000 when the invoice itself is above the threshold.
    """
    return ZERO < invoice_value(values) < EWB_THRESHOLD


def _service_invoice(ctx):
    """Service evidence from the master, source billing marker, or SAC code."""
    return ctx.is_invoice and (
        ctx.code in ("9000", "ZSER")
        or _text(ctx.values, "GSTHsnOrSacCode").strip().startswith("99")
        or (ctx.rule is not None and _eq(ctx.rule.doc_type, "Service"))
    )


def _b2c_einv_not_applicable(ctx):
    """A B2C service, credit note or ZKE consignment invoice marked EINV-NA.

    The billing-type master describes the usual B2B requirement. It must not
    turn these B2C rows into missing-E-Invoice exceptions, nor make E-Invoice
    optional on otherwise identical B2B documents. A stray populated EINV
    amount without source evidence still needs review.
    """
    return (
        ctx.g and not ctx.e
        and _eq(ctx.values.get("GstTransactionType"), "B2C")
        and _eq(ctx.values.get("GstVsEinvReason"), "EINV Not Applicable")
        and (ctx.einv is None or ctx.einv == ZERO)
        and (
            ctx.is_credit_note or _service_invoice(ctx)
            or (ctx.is_invoice and ctx.code == "ZKE"
                and _eq(ctx.values.get("GSTCustom9"), "B2BCON"))
        )
    )


def _zf2_feedback_key(ctx):
    return (_text(ctx.values, "EntityGstin").strip().upper(),
            _text(ctx.values, "DocumentNumber").strip().removesuffix(".0"))


def _feedback_accepted_invoice(ctx):
    """Sheet1's explicit, evidenced EWB-NA billing cases."""
    if not (ctx.is_invoice and ctx.g and not ctx.w and ctx.matches()
            and not _eq(ctx.values.get("GSTDocumentStatus"), "Cancelled")):
        return None
    if (ctx.code == "ZKE" and _eq(ctx.values.get("GSTCustom9"), "B2BCON")
            and _eq(ctx.values.get("GstTransactionType"), "B2B")
            and ctx.e):
        return EWB_CONSIGNMENT
    if (ctx.code in ("ZMVR", "ZMVF")
            and _eq(ctx.values.get("GSTCustom9"), "B2BBT") and ctx.e):
        return EWB_WITHIN_PREMISES
    if (ctx.code == "ZF2" and ctx.e
            and _zf2_feedback_key(ctx) in _ZF2_CONSIGNMENT_DOCUMENTS):
        return EWB_CONSIGNMENT
    if (ctx.code == "ZKE" and not ctx.e
            and _b2c_einv_not_applicable(ctx)):
        return B2CS_INVOICE_NA
    return None


def _feedback_b2cs_credit_note(ctx):
    return (ctx.code == "G2" and ctx.is_credit_note and not ctx.w
            and _eq(ctx.values.get("GSTCustom9"), "CDNR")
            and _b2c_einv_not_applicable(ctx))


# ── EINV-only netting pre-pass ───────────────────────────────────────────────
#
# An e-invoice with no GSTR-1 entry is an "INVOICE CANCELLED" row only when
# an equal-and-opposite e-invoice for the same buyer reverses it. The hub does
# not report an IRP cancellation flag, so the pairing is the only evidence —
# and it is cross-row: a row cannot answer this about itself. One batch pass
# over the EINV-only candidates groups them by (entity, bill-to, |value|),
# signs each by document type (a credit note is negative), and marks the
# members of any group whose signed total sits within ``AMOUNT_TOLERANCE`` of
# zero as netted. The classifier takes the answer; any row whose row-identity
# did not land in that set is unpaired and surfaces as an exception.
#
# Row identity is (EntityGstin, DocumentNumber, DocumentType). Document
# numbers are unique per vendor and type in this data, and it is the same key
# the importer deduplicates against, so a staged row and the stored record it
# updates agree on identity without a database id.

def _identity(values):
    return (
        (values.get("EntityGstin") or "").strip(),
        (values.get("DocumentNumber") or "").strip(),
        (values.get("DocumentType") or "").strip(),
    )


def _netting_group_key(values):
    """``(entity, bill-to, |taxable|)`` — the group an EINV-only row nets in.

    Bill-to falls back from EINV's own to GST's: a cancelled invoice carries
    the buyer only on the e-invoice side (there is no GSTR-1 row to copy from)
    while its reversing note may carry it on either, depending on which side
    was raised first.
    """
    entity = (values.get("EntityGstin") or "").strip()
    bill_to = ((values.get("EINVBillToGstin") or "").strip()
               or (values.get("GSTBillToGstin") or "").strip())
    raw = _dec(values.get("EINVDocumentTaxableValue")) or ZERO
    return entity, bill_to, abs(raw).quantize(Decimal("0.01"))


def _signed_einv(values):
    """A credit note reduces, an invoice or debit note adds. Taxable, as filed."""
    raw = _dec(values.get("EINVDocumentTaxableValue")) or ZERO
    folded = (values.get("DocumentType") or "").strip().casefold()
    return -abs(raw) if folded == "credit note" else abs(raw)


def _is_einv_only_candidate(values):
    """Rows the netting pass looks at: no GSTR-1 value, something at the IRP."""
    return gst_value_nil(values) and source_present(values, "EINV")


def netted_einv_only_ids(rows):
    """``{identity, ...}`` for EINV-only rows that net to zero in their group.

    Pass this to ``classify_values``/``build_context`` as ``netted=`` so the
    classifier can tell a cancelled-and-reversed pair (NAP > INVOICE CANCELLED,
    HEALTH_WARN) from an EINV-only row with no reversal (an exception).

    Groups of one are never netted — a single orphan row sitting at zero cannot
    reverse itself. Groups of two or more are netted when the signed sum sits
    inside ``AMOUNT_TOLERANCE``; a 4-row group of +X +X -X -X is netted
    collectively, which is what the real data does.
    """
    from collections import defaultdict
    groups = defaultdict(list)
    for values in rows:
        if not _is_einv_only_candidate(values):
            continue
        groups[_netting_group_key(values)].append(
            (_identity(values), _signed_einv(values)))

    netted = set()
    for members in groups.values():
        if len(members) < 2:
            continue
        total = sum((signed for _, signed in members), ZERO)
        if abs(total) <= AMOUNT_TOLERANCE:
            for ident, _ in members:
                netted.add(ident)
    return netted


def entity_state_code(gstin):
    """First two digits of a GSTIN are the state code — 24 is Gujarat."""
    if not gstin or len(gstin) < 2:
        return None
    try:
        return int(gstin[:2])
    except ValueError:
        return None


def _section_for_challan(rule):
    """Which GSTR-1 bucket a master-covered Challan belongs to.

    FOC (ZFC, ZSFC) and the DC/warranty Challan (ZSD) have no distinct bucket
    in the source pivot's vocabulary, so they fold into LBT as the closest
    "miscellaneous Challan" bucket.
    """
    remark = (rule.final_remark or "").casefold()
    # Match "consign" and the older "consgn" spelling. The seed used both
    # across its life, and third-party master uploads do too.
    if "consgn" in remark or "consign" in remark:
        return "CONSG"
    return "LBT"


def _note_section(is_credit_note, bill_to_gstin, gst_txn_type=None):
    """Where a credit or debit note goes.

    * Registered counterparty → CDNR / DDNR.
    * Unregistered + inter-state export (EXPWOP/SEZWOP) → CDNUR.
    * Unregistered + anything else (typically B2C) → CDNUR-B2CL.

    The last two used to collapse into one "B2CL_CDNUR" bucket; the manual
    report breaks them out because an export CDN is reported differently in
    GSTR-1 CDNUR than an inter-state B2C CDN.
    """
    if not _blank(bill_to_gstin):
        return "CDNR" if is_credit_note else "DDNR"
    txn = (gst_txn_type or "").strip().upper()
    if txn in ("EXPWOP", "EXPWP", "SEZWOP"):
        return "CDNUR"
    return "CDNUR-B2CL"


def _b2c_section(default, invoice_val, pos, entity_state):
    """B2CL when the supply is inter-state and the invoice value is above the
    Rs 1,00,000 threshold.

    ``invoice_val`` is the GSTR-1-sized *invoice* value (tax inclusive), not the
    taxable value — Notification 12/2024-CT moved the cut-off onto invoice value
    in Aug-2024, from the earlier Rs 2,50,000 on taxable value. The threshold is
    kept in ``settings.RECON_B2CL_INVOICE_THRESHOLD`` so operations can bump it
    for a one-off filing without a code change.
    """
    inter_state = (pos is not None and entity_state is not None
                   and pos != entity_state)
    return "B2CL" if (inter_state and invoice_val > b2cl_threshold()) else (default or "B2CS")


def _gstr1_section(*, gst_txn_type, is_note, is_credit_note, bill_to_gstin,
                   invoice_val, pos, entity_state, sales_types=None):
    """The GSTR-1 section a document belongs to, worked out once.

    Sharing one answer between every rule below is deliberate: an earlier
    version hard-coded "B2B" on its fully-matched shortcut, which mislabelled
    large-value B2C invoices as B2B whenever all three sources happened to
    agree — the rows least likely to be looked at twice.

    The mapping comes from the sales-type master (see sales_types.py). A code
    the master does not cover falls through to the built-in rules below, so an
    unfamiliar transaction type still classifies — conservatively — instead of
    failing.
    """
    code = (gst_txn_type or "").strip().upper()
    rule = (sales_types or {}).get(code)

    if rule is not None:
        # Credit/debit notes with no registered counterparty go to CDNUR / its
        # B2C variant, even over an export rule — the manual filing splits
        # export CDNs out of WOPAY so they land in the CDNUR line in GSTR-1
        # rather than the WOPAY one.
        if is_note and _blank(bill_to_gstin):
            return _note_section(is_credit_note, bill_to_gstin, gst_txn_type)
        # Export business otherwise outranks the note rule.
        if rule.is_export:
            return rule.gstr1_section
        if is_note:
            return _note_section(is_credit_note, bill_to_gstin, gst_txn_type)
        if rule.is_b2c:
            return _b2c_section(rule.gstr1_section, invoice_val, pos, entity_state)
        return rule.gstr1_section

    # ── no row in the master: the original built-in rules ────────────────────
    if _eq(gst_txn_type, "EXPWP"):
        return "WPAY"
    if _eq(gst_txn_type, "EXPWOP"):
        # An EXPWOP note (credit or debit) belongs in CDNUR, not WOPAY — the
        # manual splits export CDNs out of the WOPAY bucket.
        if is_note:
            return _note_section(is_credit_note, bill_to_gstin, gst_txn_type)
        return "WOPAY"
    if is_note:
        return _note_section(is_credit_note, bill_to_gstin, gst_txn_type)
    if _eq(gst_txn_type, "B2C"):
        return _b2c_section("B2CS", invoice_val, pos, entity_state)
    return "B2B"


# ── the row under consideration ──────────────────────────────────────────────

@dataclass
class Context:
    """Everything the rules need about one row, worked out once.

    Threading twenty keyword arguments through the rule functions was how the
    previous version did it, and it made the order of the rules — the thing
    that actually matters here — hard to see past the plumbing.
    """
    values: dict
    rule: Optional[object] = None
    bt_code: Optional[str] = None

    # Presence — the MAP. True when the source carries this document at all,
    # by ANY evidence: a date, a value, or its own identifier. Deliberately
    # not "has a value", so a document that exists in a source but was filed
    # without a figure still maps as present rather than vanishing.
    g: bool = False
    e: bool = False
    w: bool = False
    presence: str = "---"

    # Taxable values. The only figures reconciliation compares.
    gst: Optional[Decimal] = None
    einv: Optional[Decimal] = None
    ewb: Optional[Decimal] = None
    max_gap: Decimal = ZERO

    doc_type: str = ""
    is_invoice: bool = False
    is_credit_note: bool = False
    is_debit_note: bool = False
    is_note: bool = False
    is_challan: bool = False

    segment: str = "GST"
    section: str = "B2B"

    # The sales-type master, for the section mapping.
    sales_types: dict = field(default_factory=dict)

    # Filled in as the rules run, so the detail modal can say which rule fired.
    rule_id: str = ""
    compared: list = field(default_factory=list)
    #: Set when the segment was moved from GST to NAP because the document
    #: has no GST value — see ``_run.done``. Lets the detail modal say so.
    moved_to_nap: bool = False
    #: True when this row is an EINV-only document that nets to zero with its
    #: partners inside its (entity, bill-to, |value|) group. Decided by the
    #: ``netted_einv_only_ids`` pre-pass; unknown here means "treat as unpaired",
    #: which keeps the row visible in its filing-summary section.
    netted: bool = False

    @property
    def code(self):
        return (self.bt_code or "").upper()

    @property
    def gst_value(self):
        return self.gst if self.gst is not None else ZERO

    def present(self, source):
        return {"GST": self.g, "EINV": self.e, "EWB": self.w}[source]

    def taxable(self, source):
        return {"GST": self.gst, "EINV": self.einv, "EWB": self.ewb}[source]

    def applicable(self, source):
        """Whether this source is expected to carry the document's real value.

        With no billing-type rule, every source that is present counts. With
        one, a source the master marks NA is left out — a Branch Transfer
        challan is deliberately Rs 0 on GST while its e-way bill carries the
        real goods value, and comparing those two reported 711 perfectly
        normal rows as mismatches.
        """
        if self.rule is None:
            return True
        return {
            "GST": self.rule.gst_applicable,
            "EINV": self.rule.einv_applicable,
            "EWB": self.rule.ewb_applicable,
        }[source]

    def comparable(self):
        """``[(source, taxable value)]`` for the sources that must agree."""
        return [(source, self.taxable(source) or ZERO)
                for source in SOURCES
                if self.present(source) and self.applicable(source)]

    def gap(self, pairs=None):
        """The spread across ``pairs``; zero when fewer than two can be compared."""
        pairs = self.comparable() if pairs is None else pairs
        if len(pairs) < 2:
            return ZERO
        figures = [value for _, value in pairs]
        return max(figures) - min(figures)

    def matches(self, pairs=None):
        """True when everything comparable agrees within the tolerance."""
        return self.gap(pairs) <= AMOUNT_TOLERANCE


def build_context(values, rules, sales_types=None, netted=None):
    """Everything in ``Context``, from one row of parsed values.

    ``netted`` is the pre-pass answer from ``netted_einv_only_ids`` — a set of
    row identities that reconcile against a partner inside their group. The
    classifier only reads it for EINV-only rows (no GSTR-1 entry): when the row
    is in the set the pair cancels cleanly and goes to INVOICE CANCELLED, when
    it is not the row stays visible as an exception.
    """
    ctx = Context(values=values)
    ctx.sales_types = sales_types or {}
    ctx.netted = netted is not None and _identity(values) in netted

    # ── the MAP ──────────────────────────────────────────────────────────────
    # A source is present only on real evidence — see ``source_present``. The
    # hub writes 0 into every value column of a source that does not hold the
    # document; treating that 0 as "present" turned 93 ZCPU pick-ups a month
    # into bogus Amount Mismatches, because EINV and EWB value were both 0
    # against a real GST figure. A cancelled e-way bill is excluded here too,
    # which lets a row whose only presence was a cancelled EWB classify as
    # "EWB CANCELLED" below rather than silently reconciling against the
    # cancelled figure.
    ctx.g = source_present(values, "GST")
    ctx.e = source_present(values, "EINV")
    ctx.w = source_present(values, "EWB")
    ctx.presence = ("G" if ctx.g else "-") + ("E" if ctx.e else "-") + ("W" if ctx.w else "-")

    # ── taxable values, and nothing else ─────────────────────────────────────
    ctx.gst = _dec(values.get("GSTDocumentTaxableValue"))
    ctx.einv = _dec(values.get("EINVDocumentTaxableValue"))
    ctx.ewb = _dec(values.get("EWBDocumentTaxableValue"))

    # MaxGap is reported across every source that carries the document, whether
    # or not the master expects it to agree — it answers "how far apart are
    # these copies", which is a question about the row, not a judgement of it.
    # A zero counts: GST 0 against a valued e-way bill is exactly the gap worth
    # looking at.
    present_values = [ctx.taxable(source) or ZERO
                      for source in SOURCES if ctx.present(source)]
    ctx.max_gap = (max(present_values) - min(present_values)
                   if len(present_values) > 1 else ZERO)

    ctx.doc_type = _text(values, "DocumentType").strip()
    folded = ctx.doc_type.casefold()
    ctx.is_invoice = folded == "invoice"
    ctx.is_credit_note = folded == "credit note"
    ctx.is_debit_note = folded == "debit note"
    ctx.is_note = ctx.is_credit_note or ctx.is_debit_note
    ctx.is_challan = folded == "challan"

    # Whichever of GSTCustom1 / EINVCustom1 / EWBCustom1 actually carries the
    # code — the export puts it under the source that raised the document.
    ctx.bt_code = _first_non_blank(values.get("GSTCustom1"),
                                   values.get("EINVCustom1"),
                                   values.get("EWBCustom1"))
    ctx.rule = (rules or {}).get(ctx.code) if ctx.bt_code else None

    ctx.section = _gstr1_section(
        gst_txn_type=values.get("GstTransactionType"),
        is_note=ctx.is_note, is_credit_note=ctx.is_credit_note,
        bill_to_gstin=values.get("GSTBillToGstin"),
        invoice_val=invoice_value(values), pos=values.get("GSTPos"),
        entity_state=entity_state_code(values.get("EntityGstin")),
        sales_types=ctx.sales_types,
    )
    return ctx


def _result(ctx, remark, segment, section, health, rule_id):
    ctx.rule_id = rule_id
    ctx.compared = ctx.comparable()
    return {
        "Presence": ctx.presence,
        "ReasonRemark": remark,
        "Segment": segment,
        "Gstr1Section": section,
        "Health": health,
        "MaxGap": ctx.max_gap,
    }


# ── the classifier ───────────────────────────────────────────────────────────

def classify_values(values, rules=None, context=None, sales_types=None,
                    netted=None):
    """Classify one row; returns the six derived columns.

    Pass ``context`` (a fresh ``Context``) to find out *why* — it comes back
    carrying ``rule_id`` and ``compared``, which is what the document detail
    modal shows.

    ``netted`` is the pre-pass answer from ``netted_einv_only_ids``. Omit it
    and an EINV-only row is treated as unpaired — safer, because an unpaired
    row stays visible as an exception rather than vanishing into a cancelled
    bucket on no evidence.
    """
    ctx = build_context(values, rules or {}, sales_types or {}, netted=netted)
    result = _run(ctx)
    if context is not None:
        context.__dict__.update(ctx.__dict__)
    return result


def _run(ctx):
    """The rule chain, in the order the module docstring lists."""
    values = ctx.values

    def done(remark, segment, section, health, rule_id):
        # A document with no GST value has nothing on the GST side of the
        # filing summary, whatever else is true of it: it belongs under NAP.
        # Applied here, to every outcome, rather than in the branches that
        # happen to know about it — that is how "Missing in GSTR-1", Part-B and
        # a zero-value "All Filed Match" each stayed in GST showing 0 while the
        # one rule that did move rows to NAP (GST value null) looked complete.
        #
        # Only GST moves. GST_Hold (cancelled invoices held without payment),
        # NAP, and REVIEW are deliberate buckets of their own. The remark and
        # the section are kept as they were, so the row still reads as the
        # exception it is — it just stops being counted in the GST segment.
        # A hand-pinned row is left exactly as pinned.
        if (segment == "GST" and rule_id != "pinned"
                and gst_value_nil(values)):
            ctx.moved_to_nap = True
            segment = "NAP"
        # A Challan belongs on the NAP side of the filing summary — there is no
        # GSTR-1 bucket a delivery challan files under. Same shape as the
        # gst_value_nil guard above: segment-only, remark and section stay as
        # the chain picked them, pinned rows are never overridden. The portal
        # rule "Challan is always NAP" (seeded by migration 0010) also encodes
        # this, so the behaviour survives if this guard is ever reverted.
        if (segment == "GST" and rule_id != "pinned"
                and _eq(values.get("DocumentType"), "Challan")):
            segment = "NAP"
        chain_result = _result(ctx, remark, segment, section, health, rule_id)
        # Portal rules refine the chain — never preempt the hard exceptions
        # (cancellation, gst-value-missing, pinned). Pinned skips the lookup
        # outright. Gatepass also skips it: a populated-but-not-generated EWB
        # amount is expected in this movement and must not displace its bucket.
        if rule_id in {"pinned", "gatepass"}:
            return chain_result
        return apply_reason_rules(ctx, chain_result)

    # ── 2. a classification pinned by hand ───────────────────────────────────
    # The facts above are still refreshed; they are not what was pinned.
    if values.get("ManualReason") and not _blank(values.get("ReasonRemark")):
        return done(values.get("ReasonRemark"), values.get("Segment"),
                    values.get("Gstr1Section"), values.get("Health"), "pinned")

    # The filing team accepts an invoice as All Field Ok when GST or
    # E-Invoice has document evidence and all three taxable amounts, including the
    # supplied EWB amount, agree within the normal tolerance. Keep the EWB
    # document evidence separate: this rule accepts the matching amount for
    # reporting, but does not manufacture an EWB number/date.
    #
    # It sits above ``_hard_exceptions`` on purpose: the "EWB data missing"
    # exception below would otherwise claim exactly these rows. But it must
    # never outrank a *cancellation*. A cancelled document keeps its taxable
    # values, so all three amounts still agree and the row would read "All
    # Field Ok" when the client's report files it under NAP / INVOICE
    # CANCELLED. The three cancellation tests from ``_hard_exceptions`` are
    # therefore repeated as guards here, and the outcome goes through
    # ``done`` so the gst-value-nil and Challan guards -- and the portal
    # reason rules -- still apply to it like every other outcome.
    if (ctx.is_invoice and (ctx.g or ctx.e) and not ctx.w
            and not _service_invoice(ctx)
            and not _below_ewb_threshold(values)
            and not ewb_cancelled(values)
            and not _eq(values.get("EINVDocumentStatus"), "Cancelled")
            and not (_eq(values.get("GSTDocumentStatus"), "Cancelled")
                     and not ctx.e)
            and three_taxable_amounts_match(values)):
        return done("All Field Ok", "GST", ctx.section or "B2B",
                    HEALTH_OK, "matched-amounts-ewb-evidence-missing")

    # ── 3. exceptions that are not about amounts ─────────────────────────────
    outcome = _hard_exceptions(ctx, done)
    if outcome is not None:
        return outcome

    feedback_remark = _feedback_accepted_invoice(ctx)
    if feedback_remark is not None:
        return done(feedback_remark, "GST", ctx.section, HEALTH_OK,
                    "filing-feedback-accepted")

    # ── 4. document-type rules — ZCPU, ZSCE, ZSP ─────────────────────────────
    if (ctx.is_challan and _eq(ctx.values.get("EWBCustom1"), "YSME")
            and ctx.w and not ctx.g and not ctx.e):
        return done("All Field Ok-EWB-Jobwork", "NAP", "JOBWORK",
                    HEALTH_OK, "challan-jobwork-source-marker")

    # ZFC is the source marker for an ITC-reversal Challan.  It is valid even
    # when the portal transaction type is OTH (not only B2B); the EWB-only
    # Maharashtra row uses exactly that shape.
    if (ctx.is_challan and _eq(ctx.values.get("EWBCustom1"), "ZFC")
            and ctx.w and not ctx.g and not ctx.e):
        return done("All Field Ok-EWB-ITC_REV", "ITC_REV", "ITC_REV",
                    HEALTH_OK, "challan-itc-reversal-source-marker")

    if ctx.rule is not None:
        segment, section = _rule_buckets(ctx)
        outcome = _document_type_rules(ctx, done, segment, section)
        if outcome is not None:
            return outcome

    # ── 5 & 6. source availability, then the three-way taxable comparison ────
    if ctx.rule is not None:
        return _by_master(ctx, done)

    return _without_master(ctx, done)


def _hard_exceptions(ctx, done):
    """Cancellations, a document filed nowhere, Part-B — none amount-based."""
    values = ctx.values

    # A source is present but carries no taxable value: there is nothing to
    # reconcile against, and that is worth saying rather than silently
    # comparing zero.
    #
    # Segment is NAP, not REVIEW: the user's rule is that any document carrying
    # no GST value belongs on the Non-Applicable side of the filing summary.
    # The remark is still kept honest ("review") so the row surfaces as an
    # exception on the Records screen; it just does not inflate the GST
    # segment's totals in the summary.
    if ctx.g and ctx.gst is None and ctx.applicable("GST"):
        return done("GST value missing - review", "NAP", "UNMAPPED",
                    HEALTH_BAD, "gst-value-missing")

    if _eq(values.get("GSTDocumentStatus"), "Cancelled") and not ctx.e:
        return done("Invoice Cancel", "GST_Hold", "WOPAY-INVOICE CANCELLED",
                    HEALTH_BAD, "gst-cancelled")

    if (_eq(values.get("EINVDocumentStatus"), "Cancelled")
            and ewb_cancelled(values) and not ctx.g):
        return done("EWB and EINV cancelled", "NAP", "INVOICE CANCELLED",
                    HEALTH_WARN, "einv-ewb-cancelled")

    if _eq(values.get("EINVDocumentStatus"), "Cancelled"):
        return done("EINV Cancelled - reversal booked", "NAP", "INVOICE CANCELLED",
                    HEALTH_WARN, "einv-cancelled")

    # This single ZF2 row was explicitly accepted in Sheet1 as below Rs 50K,
    # despite the portal saying EINV Applicable. Keep the exception tied to
    # that document; invoice value alone never waives a B2B E-Invoice.
    if (ctx.code == "ZF2" and ctx.is_invoice and ctx.presence == "G--"
            and _zf2_feedback_key(ctx) == _ZF2_LOW_VALUE_DOCUMENT
            and _below_ewb_threshold(values) and ctx.einv in (None, ZERO)):
        return done(EWB_LOW_VALUE, "GST", ctx.section, HEALTH_OK,
                    "filing-feedback-low-value-document")

    # Keep a populated-but-unverifiable source amount visible for follow-up.
    # It is not used as evidence for matching; it is reported in its own red
    # row so the filing team can correct the source instead of losing the sum.
    if (ctx.g and not ctx.e and ctx.applicable("EINV")
            and not _b2c_einv_not_applicable(ctx)
            and ctx.einv is not None):
        return done("E-Invoice data missing - amount pending validation",
                    "GST", ctx.section or "B2B", HEALTH_BAD,
                    "missing-einvoice-source")
    ewb_metadata_hint = (
        not _blank(values.get("EwbNumber"))
        or not _blank(values.get("EWBDocumentDate"))
        or _eq(values.get("GstVsEwbSection"), "EwbMatched")
    )
    if (ctx.g and not ctx.w and ctx.applicable("EWB")
            and ctx.ewb is not None and ewb_metadata_hint):
        return done("EWB data missing - amount pending validation",
                    "GST", ctx.section or "B2B", HEALTH_BAD,
                    "missing-ewb-source")

    # Keep an incomplete three-way document as its own detail row.  The
    # source-presence predicate already ensures that only GST/EWB (the sources
    # that actually exist) contribute amounts; the missing E-Invoice is not
    # silently folded into a matched bucket or hidden in an exception sheet.
    if (ctx.g and not ctx.e and ctx.applicable("EINV")
            and not _b2c_einv_not_applicable(ctx)):
        return done("Missing E-Invoice", "GST", ctx.section or "B2B",
                    HEALTH_WARN, "missing-einvoice-source")

    # The portal's DATE verdict is kept; its VALUE verdict is not — that one
    # compares document values, which is the comparison this module no longer
    # makes. See the module docstring.
    ewb_reason = _text(values, "GstVsEwbReason").casefold()
    if _eq(values.get("GstVsEwbSection"), "EwbMismatched") and "document date" in ewb_reason:
        return done("Date mismatch - GST vs EWB", "GST", "EXCEPTION",
                    HEALTH_BAD, "portal-date-mismatch")

    einv_reason = _text(values, "GstVsEinvReason").casefold()
    if (_eq(values.get("GstVsEinvSection"), "EinvMismatched")
            and "document value" not in einv_reason):
        return done("Mismatch - GST vs EINV", "GST", "EXCEPTION",
                    HEALTH_BAD, "portal-einv-mismatch")

    # A row whose only presence is a cancelled e-way bill: it is not reconciling
    # against anything — ``source_present`` already excluded the EWB — so give
    # it its own band on the summary rather than letting it fall through to the
    # unclassified or EWB-only paths. GST and EINV are unaffected: a row with a
    # live GST or EINV AND a cancelled EWB classifies normally, and its EWB
    # figure still counts towards the EWB column — the drill-down discloses the
    # cancellation rather than the total hiding it (see ``pivot.pivot_groups``).
    if ewb_cancelled(values) and not ctx.g and not ctx.e and not _is_gatepass_shape(ctx):
        reason = _text(values, "EWBCancelledReason").strip() or "cancelled on portal"
        return done(f"EWB Cancelled - {reason}", "NAP", EWB_CANCELLED_SECTION,
                    HEALTH_WARN, "ewb-cancelled-only")

    # Filed at the IRP but not in GSTR-1 — a billing type the master marks
    # GST = NA (ZSP, ZJBE, the branch transfers) is not "missing" from a return
    # it never belonged in. For everyone else, the netting pre-pass decides:
    #
    # * A row paired by an equal-and-opposite e-invoice for the same buyer is a
    #   cancellation we have evidence for, and goes to NAP > INVOICE CANCELLED.
    # * A row with no partner is treated as an exception, not quietly hidden.
    #   The old rule hid 4 real orphans worth Rs 48 lakh by labelling every
    #   EINV-only doc as INVOICE CANCELLED on no evidence; this one does not.
    if not ctx.g and ctx.e and ctx.applicable("GST"):
        if ctx.netted:
            if ewb_cancelled(values):
                return done("EINV reversed - EWB cancelled", "NAP", "INVOICE CANCELLED",
                            HEALTH_WARN, "einv-reversed-ewb-cancelled")
            if ctx.w and _eq(values.get("EWBPushStatus"), "Expired"):
                return done("EINV reversed - EWB expired", "NAP", "INVOICE CANCELLED",
                            HEALTH_WARN, "einv-reversed-ewb-expired")
            if ctx.w:
                return done("EINV reversed - EWB present", "NAP", "INVOICE CANCELLED",
                            HEALTH_WARN, "einv-reversed-ewb-present")
            return done("EINV reversed - EWB not available", "NAP", "INVOICE CANCELLED",
                        HEALTH_WARN, "einv-reversed-ewb-unavailable")
        return done(EINV_ONLY_UNPAIRED, "GST", "EXCEPTION",
                    HEALTH_BAD, "einv-only-unpaired")

    if ctx.w and _eq(values.get("PartBStatus"), "N"):
        # A gate-pass movement — presence=--W Challan with EWBTxnType=OTH and
        # no billing code — does not raise Part-B tracking the same way a
        # supply e-way bill does, so a missing Part-B here is not an exception.
        # The row carries on to the GATEPASS branch below.
        is_gatepass = (
            ctx.is_challan and ctx.presence == "--W" and ctx.rule is None
            and _eq(values.get("EWBTransactionType"), "OTH")
        )
        if not is_gatepass:
            return done("Part-B not updated", "GST", "EXCEPTION",
                        HEALTH_WARN, "part-b")

    return None


def _rule_buckets(ctx):
    """The Segment and GSTR-1 section a master-covered row belongs to."""
    rule = ctx.rule
    if rule.doc_type == "Challan":
        return "NAP", _section_for_challan(rule)
    if rule.doc_type == "Jobwork":
        return "NAP", "JOBWORK"
    if rule.doc_type == "Exempt":
        # No exempt-coded row exists in either sample export to check this
        # bucket against — verify once one shows up in a real filing.
        return "GST", "EXEMPT"
    # A billing type whose master row marks GST = NA has no GST filing to
    # belong to, however the SAP side spells it (Invoice, Service, Scrap
    # Invoice). It is Non-Applicable on the summary.
    if not rule.gst_applicable:
        return "NAP", ctx.section
    return "GST", ctx.section


def _document_type_rules(ctx, done, segment, section):
    """ZCPU, ZSCE and ZSP — the rules that outrank everything generic.

    Each returns None when its own conditions do not apply, so the row carries
    on to the ordinary master path rather than being swallowed here.
    """
    rule = ctx.rule

    # ── ZCPU — Consignment Pick-Up ───────────────────────────────────────────
    # E-Invoice is not applicable for ZCPU, but EWB is. Keep this ahead of the
    # generic master path so a missing e-invoice never becomes an exception and
    # a missing e-way bill gets the business-facing remark the filing team uses.
    if ctx.code == "ZCPU":
        if not ctx.w:
            return done(ZCPU_EWB_MISSING, segment, section, HEALTH_WARN,
                        "ZCPU/ewb-missing")
        return done(rule.final_remark or OK, segment, section, HEALTH_OK, "ZCPU/pick-up")

    # ── ZFC — FOC sale on a Delivery Challan: ITC reversal ──────────────────
    # ZFC moves goods out as a sample, which is treated as a self-supply
    # requiring Input Tax Credit reversal. The manual filing separates these
    # from LBT branch transfers into their own ITC_REV segment, so the summary
    # can tie back to the ITC-reversal line in GSTR-3B.
    #
    # Only route to ITC_REV when GSTR-1 actually carries the row (323 of 325
    # real rows). An EWB-only ZFC challan has no GSTR-1 entry to reverse ITC
    # against — the row stays on the standard master path, where it surfaces
    # as a missing-source exception rather than slipping into ITC_REV on no
    # GST evidence.
    if ctx.code == "ZFC" and ctx.is_challan and ctx.g:
        return done(ZFC_ITC_REV, "ITC_REV", "ITC_REV",
                    HEALTH_OK, "ZFC/itc-reversal")

    # ── ZSCE — Scrap Invoice ─────────────────────────────────────────────────
    # The master marks EWB Applicable while its own Final Remark says
    # "EWB-NA-Scrap"; the two contradict each other, so ZSCE is answered here
    # rather than by the generic missing-source logic.
    if ctx.code == "ZSCE":
        if ctx.g and ctx.e and ctx.w and ctx.matches():
            return done(OK, segment, section, HEALTH_OK, "ZSCE/all-three-match")
        if ctx.g and ctx.e and not ctx.w and ctx.matches():
            # A missing e-way bill is not an amount mismatch here.
            return done(ZSCE_NO_EWB, segment, section, HEALTH_OK, "ZSCE/no-ewb")
        return None

    # ── ZSP — Challan / Job Work ─────────────────────────────────────────────
    # The e-way bill is mandatory for job work. This outranks the generic
    # missing-e-way-bill handling, which would otherwise call it "Dispatched
    # Pending" — a job work challan without one is not pending, it is wrong.
    # When the e-way bill is present the row reads "All Filed OK" (the business
    # team's wording), rather than the plain "OK" the generic path produces.
    if ctx.code == "ZSP":
        if rule.ewb_applicable and not ctx.w:
            return done(ZSP_EWB_MISSING, segment, section, HEALTH_BAD, "ZSP/ewb-missing")
        if ctx.w and ctx.matches():
            return done(ZSP_ALL_FILED, segment, section, HEALTH_OK, "ZSP/ewb-present")
        return None

    return None


def _by_master(ctx, done):
    """A row the billing-type master covers."""
    rule = ctx.rule
    segment, section = _rule_buckets(ctx)

    # Orthogonal to billing type: an EWB-only Challan moving B2B goods is an
    # ITC reversal, which the master has no column to express.
    if ctx.presence == "--W" and ctx.is_challan and _eq(
            ctx.values.get("EWBTransactionType"), "B2B"):
        return done("All Field Ok-EWB-ITC_REV", "ITC_REV", "ITC_REV",
                    HEALTH_OK, "itc-reversal")

    if not rule.doc_type_ok(ctx.doc_type):
        found = ctx.doc_type if ctx.doc_type else "(blank)"
        return done(
            f"Wrong DocumentsType - billing type {ctx.bt_code} ({rule.description}) "
            f"expects {rule.expected_label}, found {found}",
            segment, section, HEALTH_BAD, "wrong-doc-type")

    # ── 5. is a mandatory source missing? ────────────────────────────────────
    # Only a MISSING mandatory source counts. A source the master marks NA but
    # which is present anyway is never flagged: at least eight billing types
    # carry an NA source on almost every row, and flagging the extra would put
    # roughly a fifth of a normal import into the exception queue.
    #
    # The Rs 50,000 threshold is a supply-invoice rule, measured on the
    # tax-inclusive invoice/consignment value. A Challan exists
    # precisely because goods are moving, so it needs an e-way bill whenever it
    # exists — no low-value grace period.
    # ZSCE is excluded outright: the master marks EWB Applicable while its own
    # Final Remark says "EWB-NA-Scrap", and the rule above has already decided
    # that a scrap sale without an e-way bill is fine. Leaving it in the
    # missing list would let the generic "EWB not generated" wording answer a
    # ZSCE row whose real problem is that two of its figures disagree.
    ewb_carve_out = ctx.code == "ZSCE" or (
        rule.ewb_applicable and not ctx.w
        and _below_ewb_threshold(ctx.values) and not ctx.is_challan)

    missing = []
    if rule.gst_applicable and not ctx.g:
        missing.append("GST")
    if (rule.einv_applicable and not ctx.e
            and not _b2c_einv_not_applicable(ctx)):
        missing.append("E-Invoice")
    if rule.ewb_applicable and not ctx.w and not ewb_carve_out:
        missing.append("E-Way Bill")

    if missing:
        if missing == ["E-Way Bill"]:
            # A Challan with no value recorded anywhere is an empty placeholder
            # document with nothing to reconcile, not a dispatch waiting to
            # happen.
            if ctx.is_challan and not any(
                    (ctx.taxable(source) or ZERO) != ZERO for source in SOURCES):
                # Branch-transfer Challans within a single city carry no e-way
                # bill because none is required; the manual report calls these
                # out as such rather than lumping them with waiting-for-EWB
                # challans.
                if ctx.code in ("ZSTI", "ZSTA", "ZSTR"):
                    return done("All Field Ok-Within City", segment, section,
                                HEALTH_OK, "within-city")
                return done("No value recorded - EWB not generated", segment, section,
                            HEALTH_OK, "empty-challan")
            # Same label whether it is an Invoice or a Challan waiting on its
            # e-way bill: billed or issued, e-way bill not raised. A
            # billing-type row may still set its own `pending_remark`, which
            # wins when present; none does.
            if ctx.is_invoice or ctx.is_challan:
                remark = (rule.pending_remark or "").strip() or EWB_NOT_GENERATED
                return done(remark, segment, section,
                            HEALTH_WARN, "dispatch-pending")

        # An invoice filed in GSTR-1 but still waiting on its e-invoice is a
        # dispatch in progress, not a hard "missing" error. The verbose
        # "Missing E-Invoice, E-Way Bill - billing type X requires it" wording
        # hid these in with real mismatches; the single "EWB not generated"
        # wording calls them out so operations can chase them. Same treatment
        # whether the e-way bill is also absent (the common ZBUT shape) or
        # already present with no e-invoice (the stragglers).
        if ctx.is_invoice and ctx.g and not ctx.e and "E-Invoice" in missing:
            return done(EWB_NOT_GENERATED, segment, section, HEALTH_WARN,
                        "ZBUT/dispatch-pending")

        return done(
            f"Missing {', '.join(missing)} - billing type {ctx.bt_code} requires it",
            segment, section, HEALTH_BAD, "missing-mandatory")

    # ── 6. the three-way taxable comparison ──────────────────────────────────
    # Filed under GST/EXCEPTION rather than the billing type's own buckets, so
    # every amount mismatch lands in one place on the filing summary however
    # it arose.
    if not ctx.matches():
        return done(AMOUNT_MISMATCH, "GST", "EXCEPTION", HEALTH_BAD, "amount-mismatch")

    # The filing remark should explain *why* an otherwise required source is
    # absent. A master's generic final remark is appropriate when everything
    # is present, but conceals these accepted exceptions (including a B2C
    # service or note for which the hub explicitly says EINV is not applicable).
    if ctx.is_credit_note and _b2c_einv_not_applicable(ctx) and not ctx.w:
        remark = (B2CS_CREDIT_NOTE_NA if _feedback_b2cs_credit_note(ctx)
                  else EWB_CREDIT_NOTE)
        return done(remark, segment, section, HEALTH_OK,
                    "b2c-credit-note")
    if (ctx.g and not ctx.w and _service_invoice(ctx)
            and (ctx.e or _b2c_einv_not_applicable(ctx))):
        return done(EWB_SERVICES, segment, section, HEALTH_OK,
                    "service-no-ewb")
    if (ctx.is_invoice and not ctx.w and ctx.g and ctx.e
            and rule.ewb_applicable and _below_ewb_threshold(ctx.values)):
        return done(EWB_LOW_VALUE, segment, section, HEALTH_OK,
                    "below-threshold")

    # ── 7. it reconciles. The master's own wording is the most specific thing
    #       we have to say about it.
    return done(rule.final_remark or OK, segment, section, rule.health or HEALTH_OK,
                "master-final-remark")


def _without_master(ctx, done):
    """A row whose billing-type code is blank, or not one the master covers."""
    values = ctx.values
    section = ctx.section
    ewb_txn_type = values.get("EWBTransactionType")
    category = _text(values, "GSTCustom1").strip().upper()

    # ── 6. the three-way taxable comparison ──────────────────────────────────
    # With no master to say which sources should agree, every source that
    # carries the document is compared.
    if not ctx.matches():
        return done(AMOUNT_MISMATCH, "GST", "EXCEPTION", HEALTH_BAD, "amount-mismatch")

    # ── Challan with no billing-type match ───────────────────────────────────
    # Same policy as the master-driven Challan branch: a Challan needs an
    # e-way bill whenever it exists, and an e-invoice is not expected on one.
    # Always NAP, never GST/REVIEW.
    if ctx.is_challan:
        # Gate-pass rows are identified by the portal's OTH transaction type
        # and the absence of a source-side custom billing code.  Presence is
        # deliberately not part of this test: the filing report includes
        # gate-passes whose EWB is not generated yet, and it counts their EWB
        # amount like any other — the manual report sums the taxable column
        # outright, so the pivot does too (see ``pivot.pivot_groups``).
        if _is_gatepass_shape(ctx):
            return done(_gatepass_remark(ctx), "GATEPASS", "GATEPASS",
                        HEALTH_OK, "gatepass")

        # One Gujarat Challan is labelled JOBWORK by the source report even
        # though its EWB transaction type is EXPWP (the other 133 Jobwork
        # rows use JW).  EWBCustom1=YSME is the source-side marker for this
        # exact Challan shape; invoices carrying YSME remain ordinary GST
        # rows and are not routed here.
        if (_eq(values.get("EWBCustom1"), "YSME") and ctx.w
                and not ctx.g and not ctx.e):
            return done("All Field Ok-EWB-Jobwork", "NAP", "JOBWORK",
                        HEALTH_OK, "challan-jobwork-source-marker")

        ch_section = "CONSG" if category in ("ZCFU", "ZCPU") else "LBT"
        if ctx.presence == "--W" and _eq(ewb_txn_type, "JW"):
            return done("All Field Ok-EWB-Jobwork", "NAP", "JOBWORK", HEALTH_OK,
                        "challan-jobwork")
        if ctx.presence == "--W" and _eq(ewb_txn_type, "B2B"):
            return done("All Field Ok-EWB-ITC_REV", "ITC_REV", "ITC_REV", HEALTH_OK,
                        "challan-itc-reversal")
        # An e-way-bill-only Challan with EWBTransactionType=OTH and no billing
        # code is a gate-pass movement — scrap, robot, or an internal transfer
        # that was never raised as a tax document. The manual report keeps
        # these in their own GATEPASS segment so they do not inflate LBT.
        if ctx.presence == "--W" and _eq(ewb_txn_type, "OTH"):
            return done(_gatepass_remark(ctx), "GATEPASS", "GATEPASS",
                        HEALTH_OK, "gatepass")
        if ctx.w:
            return done(f"All Field Ok-EWB-{ch_section}", "NAP", ch_section,
                        HEALTH_OK, "challan-ewb")
        if not any((ctx.taxable(source) or ZERO) != ZERO for source in SOURCES):
            return done("No value recorded - EWB not generated", "NAP", ch_section,
                        HEALTH_OK, "empty-challan")
        return done(EWB_NOT_GENERATED, "NAP", ch_section, HEALTH_WARN,
                    "challan-dispatch-pending")

    # ── documents on the e-way bill portal only ──────────────────────────────
    if ctx.presence == "--W":
        if _eq(ewb_txn_type, "JW"):
            return done("All Field Ok-EWB-Jobwork", "NAP", "JOBWORK", HEALTH_OK,
                        "ewb-only-jobwork")
        return done("EWB only - review", "NAP", "EWB ONLY", HEALTH_WARN, "ewb-only")

    if ctx.is_note:
        remark = (B2CS_CREDIT_NOTE_NA if _feedback_b2cs_credit_note(ctx)
                  else EWB_CREDIT_NOTE if ctx.is_credit_note
                  and _b2c_einv_not_applicable(ctx) and not ctx.w
                  else "All Field Ok-EWB-NA-CN")
        return done(remark, "GST", section, HEALTH_OK, "note")

    if section in ("WPAY", "WOPAY"):
        # A cancelled export invoice is still worth a look.
        cancelled = _eq(values.get("GSTDocumentStatus"), "Cancelled")
        return done("Invoice Cancel" if cancelled else OK, "GST", section,
                    HEALTH_BAD if cancelled else HEALTH_OK, "export")

    # ── filed on all three, and the taxable values agree ─────────────────────
    if ctx.presence == "GEW":
        return done(OK, "GST", section, HEALTH_OK, "all-three-match")

    # ── GST + e-invoice, e-way bill legitimately absent ──────────────────────
    if ctx.presence == "GE-":
        # SAC 99xx and service billing markers describe a service, which has
        # nothing to move, even if its invoice is below the value threshold.
        if _service_invoice(ctx):
            return done(EWB_SERVICES, "GST", section, HEALTH_OK,
                        "services")
        if "waste" in _text(values, "GSTDescription").casefold():
            return done("All Field Ok-EWB-NA(Scrap)", "GST", section, HEALTH_OK, "scrap")
        if category in ("ZCSA", "ZCPU"):
            return done("All Field Ok-EWB-NA(Consign.)", "GST", section, HEALTH_OK,
                        "consignment")
        if _below_ewb_threshold(values):
            return done(EWB_LOW_VALUE, "GST", section, HEALTH_OK,
                        "below-threshold")

        sec9 = _text(values, "GSTCustom9").strip().upper()
        if sec9 in ("DCSAMPLE", "CHL"):
            return done("Only Invoice Material on DC", "GST", section, HEALTH_WARN,
                        "material-on-dc")

    if (ctx.is_invoice and ctx.g and not ctx.w
            and _b2c_einv_not_applicable(ctx)):
        return done(EWB_SERVICES, "GST", section, HEALTH_OK, "services")

    if (ctx.g and not ctx.w and ctx.is_invoice
            and invoice_value(values) >= EWB_THRESHOLD):
        return done(EWB_NOT_GENERATED, "GST", section, HEALTH_WARN,
                    "invoice-dispatch-pending")

    if ctx.presence == "G-W":
        return done("EINV Not Applicable", "GST", section, HEALTH_OK, "einv-na")

    if ctx.presence == "G--" and ctx.is_invoice:
        return done(EWB_NOT_GENERATED, "GST", section, HEALTH_WARN,
                    "invoice-dispatch-pending")

    return done(UNCLASSIFIED, "REVIEW", "UNMAPPED", HEALTH_BAD, "unclassified")


# ── portal-authored reason rules ─────────────────────────────────────────────
#
# Rules authored on /reconciliation/reason-rules/ run AFTER the hard-coded chain
# above. They REFINE the chain's answer — a blank output field keeps whatever
# the chain picked, so a rule can override just the segment, just the remark,
# or everything at once. First match by priority wins.
#
# Hard exceptions (cancellation, gst-value-missing, pinned) are decided by the
# chain and are never preempted here. Pinned rows skip the lookup outright in
# ``_run.done``; the other hard exceptions go through but a rule can still
# refine their segment or wording if a portal author wants it to.
#
# The loaded ruleset is cached per process and invalidated by a signal on
# ``ReconReasonRule`` save/delete (see apps.py). A module-local version counter
# protects callers that race with a save during a batch classify.
#
# The signal only fires in the process that saved the rule — the web server —
# while imports may run in the Celery worker. So a save also writes a fresh
# token to the shared cache (Redis), and every process compares the token its
# ruleset was loaded under against the shared one, at most every few seconds.
# No token (no Redis, or Redis down) falls back to the signal alone, which is
# exact for a single process; a worker job also reloads at its start
# (importer.run_job), so it never runs a whole batch on an old ruleset.

_REASON_RULES_CACHE = None
_REASON_RULES_VERSION = 0
_REASON_RULES_TOKEN_KEY = "recon:reason_rules_token"
_REASON_RULES_TOKEN = None        # the shared token the cached ruleset was loaded under
_TOKEN_CHECKED_AT = 0.0
_TOKEN_CHECK_SECONDS = 5


def _shared_rules_token():
    try:
        from django.core.cache import cache
        return cache.get(_REASON_RULES_TOKEN_KEY)
    except Exception:  # noqa: BLE001 — a cache problem must never stop classifying
        return None


def _invalidate_reason_rules_cache(broadcast=True):
    """Drop the cached ruleset so the next ``apply_reason_rules`` reloads it.

    ``broadcast`` also tells every other process (see the note above); a
    local-only reload — a job starting — passes False.
    """
    global _REASON_RULES_CACHE, _REASON_RULES_VERSION
    _REASON_RULES_CACHE = None
    _REASON_RULES_VERSION += 1
    if broadcast:
        try:
            from django.core.cache import cache
            cache.set(_REASON_RULES_TOKEN_KEY, uuid.uuid4().hex, None)
        except Exception:  # noqa: BLE001
            pass


def _load_reason_rules():
    """Active rules sorted by priority. Cached per process."""
    global _REASON_RULES_CACHE, _REASON_RULES_TOKEN, _TOKEN_CHECKED_AT
    if _REASON_RULES_CACHE is not None:
        now = time.monotonic()
        if now - _TOKEN_CHECKED_AT < _TOKEN_CHECK_SECONDS:
            return _REASON_RULES_CACHE
        _TOKEN_CHECKED_AT = now
        token = _shared_rules_token()
        if token is None or token == _REASON_RULES_TOKEN:
            return _REASON_RULES_CACHE
        _invalidate_reason_rules_cache(broadcast=False)  # another process saved a rule

    token = _shared_rules_token()
    try:
        from .models import ReconReasonRule
        rules = list(ReconReasonRule.objects.filter(is_active=True)
                     .order_by("priority", "name"))
    except Exception:
        rules = []
    _REASON_RULES_CACHE = rules
    _REASON_RULES_TOKEN = token
    _TOKEN_CHECKED_AT = time.monotonic()
    return rules


def _presence_sign(value):
    """``'+'``, ``'-'``, ``'0'`` — the sign a ``gst_value_sign`` rule matches on."""
    dec = _dec(value)
    if dec is None or not dec.is_finite() or abs(dec) < _HALF_A_UNIT:
        return "0"
    return "+" if dec > 0 else "-"


def _reason_rule_matches(rule, ctx, chain_result):
    """Every non-blank criterion must match. Blank criteria are "don't care"."""
    if rule.billing_type_code and (
            ctx.code != rule.billing_type_code.strip().upper()):
        return False
    if rule.document_type and not _eq(ctx.doc_type, rule.document_type):
        return False
    if rule.presence_mask and ctx.presence != rule.presence_mask.strip().upper():
        return False
    if rule.gstr1_section_in:
        allowed = {s.strip().casefold() for s in rule.gstr1_section_in.split(",")
                   if s.strip()}
        if (chain_result.get("Gstr1Section") or "").casefold() not in allowed:
            return False
    if rule.gst_txn_type and not _eq(
            ctx.values.get("GstTransactionType"), rule.gst_txn_type):
        return False
    if rule.is_credit_note is not None and ctx.is_credit_note != rule.is_credit_note:
        return False
    if rule.gst_value_sign:
        if _presence_sign(ctx.values.get("GSTDocumentValue")) != rule.gst_value_sign:
            return False
    if rule.condition_expr:
        try:
            conditions = json.loads(rule.condition_expr)
        except (TypeError, ValueError):
            return False
        if not isinstance(conditions, dict):
            return False
        if "source_presence" in conditions:
            if ctx.presence != str(conditions["source_presence"]).upper():
                return False
        if "ewb_transaction_type" in conditions and not _eq(
                ctx.values.get("EWBTransactionType"),
                conditions["ewb_transaction_type"]):
            return False
        if ("billing_code_blank" in conditions
                and (not bool(ctx.code)) != conditions["billing_code_blank"]):
            return False
        all_sources_present = ctx.g and ctx.e and ctx.w
        if ("all_sources_present" in conditions
                and all_sources_present != conditions["all_sources_present"]):
            return False
        if "all_three_values_within_tolerance" in conditions:
            figures = [ctx.gst, ctx.einv, ctx.ewb]
            within_tolerance = (
                all_sources_present and not any(v is None for v in figures)
                and max(figures) - min(figures) <= AMOUNT_TOLERANCE
            )
            if within_tolerance != conditions["all_three_values_within_tolerance"]:
                return False
        for source in conditions.get("amount_without_evidence", []):
            # A cancelled EWB had evidence, but it is no longer a live source.
            # Do not mislabel its retained amount as missing document data;
            # the cancellation rule handles that case separately.
            if source == "EWB" and ewb_cancelled(ctx.values):
                return False
            if ctx.present(source) or ctx.taxable(source) is None:
                return False
    return True


def apply_reason_rules(ctx, chain_result):
    """The chain's result, refined by the first matching portal rule.

    Non-blank output fields of the matching rule overwrite the chain's. A blank
    output keeps the chain's slot — "segment-only override" and "remark-only
    override" are the common shapes. Returns a (possibly) modified copy of
    ``chain_result``.
    """
    for rule in _load_reason_rules():
        if _reason_rule_matches(rule, ctx, chain_result):
            refined = dict(chain_result)
            if rule.segment:
                refined["Segment"] = rule.segment
            if rule.gstr1_section:
                refined["Gstr1Section"] = rule.gstr1_section
            if rule.reason_remark:
                refined["ReasonRemark"] = rule.reason_remark
            if rule.health:
                refined["Health"] = rule.health
            return refined
    return chain_result


# ── why a row says what it says ──────────────────────────────────────────────
#
# One sentence per rule id, for the document detail modal. Written here rather
# than in the view so the explanation sits beside the rule it explains — the
# two go out of step the moment they live in different files.

RULE_EXPLANATIONS = {
    "pinned": "Someone pinned this classification by hand, so the rules leave it alone.",
    "gst-value-missing": "GSTR-1 carries this document but no taxable value, so there is nothing to reconcile against.",
    "gst-cancelled": "Cancelled in GSTR-1, with no e-invoice behind it.",
    "einv-cancelled": "Cancelled at the IRP, so a reversal is expected.",
    "portal-date-mismatch": "The portal itself reports the GST and e-way bill dates as different.",
    "portal-einv-mismatch": "The portal itself reports GSTR-1 and the e-invoice as mismatched.",
    "einv-only-netted": "An e-invoice with no GSTR-1 entry whose matching note nets it to zero inside its (entity, bill-to, |value|) group — a cancelled-and-reversed pair.",
    "einv-ewb-cancelled": "The source marks the e-invoice and e-way bill cancelled; no GST document is present.",
    "einv-reversed-ewb-cancelled": "The e-invoice has an offsetting reversal and the e-way bill is marked cancelled.",
    "einv-reversed-ewb-expired": "The e-invoice has an offsetting reversal and the e-way bill is marked expired.",
    "einv-reversed-ewb-present": "The e-invoice has an offsetting reversal and an e-way bill is present.",
    "einv-reversed-ewb-unavailable": "The e-invoice has an offsetting reversal and no e-way bill evidence is present.",
    "einv-only-unpaired": "An e-invoice with no GSTR-1 entry and no partner inside its group — the reversal evidence a cancellation needs is missing.",
    "ewb-cancelled-only": "The only presence this row had was a cancelled e-way bill. Nothing reconciles against it; it sits on the EWB CANCELLED band as a memo.",
    "ZCPU/pick-up": "ZCPU is a consignment pick-up. E-Invoice is not applicable, and the required e-way bill is present.",
    "ZFC/itc-reversal": "ZFC moves goods out as a delivery-challan sample, which triggers an Input Tax Credit reversal.",
    "ZBUT/dispatch-pending": "An invoice billed in GSTR-1 while its e-invoice is still pending — reported as EWB not generated so operations can chase it.",
    "gatepass": "An e-way-bill-only challan with no billing-type code — a gate-pass movement, not a tax supply.",
    "within-city": "A branch-transfer challan with no e-way bill: the movement is within the same city, where none is required.",
    "part-b": "An e-way bill exists but its Part-B transport details were never added.",
    "ZCPU/ewb-missing": "ZCPU is a consignment pick-up. Its e-invoice is not applicable, so the e-way bill is the only thing that can be missing — and it is.",
    "ZSCE/all-three-match": "ZSCE scrap sale: GSTR-1, the e-invoice and the e-way bill all carry it and their taxable values agree.",
    "ZSCE/no-ewb": "ZSCE scrap sale: GSTR-1 and the e-invoice agree, and a scrap sale does not need an e-way bill.",
    "ZSP/ewb-missing": "ZSP is a job-work challan, where the e-way bill is mandatory. None is present.",
    "ZSP/ewb-present": "ZSP job-work challan with its mandatory e-way bill present, and nothing left that disagrees.",
    "itc-reversal": "An e-way-bill-only challan moving B2B goods — an ITC reversal.",
    "wrong-doc-type": "The billing-type master expects a different document type from the one filed.",
    "empty-challan": "A challan with no value recorded in any source — a placeholder, not a dispatch.",
    "dispatch-pending": "Billed or issued, but the e-way bill has not been raised yet.",
    "service-no-ewb": "A service invoice needs no e-way bill. If its e-invoice is absent, the B2C source verdict explicitly marks E-Invoice not applicable.",
    "b2c-credit-note": "A B2C credit note explicitly marked E-Invoice not applicable by the source; no e-way bill is required for the note.",
    "filing-feedback-accepted": "The filing team's accepted consignment, within-premises, or B2CS billing case, identified by its source billing marker and document evidence.",
    "filing-feedback-low-value-document": "This specific ZF2 document was marked accepted below Rs 50,000 in the filing feedback, although its source says E-Invoice Applicable.",
    "missing-mandatory": "A source the billing-type master marks mandatory is not present.",
    "amount-mismatch": "The sources that should agree differ by more than the tolerance.",
    "master-final-remark": "Everything the billing-type master requires is present and the taxable values agree.",
    "challan-jobwork": "An e-way-bill-only challan moving job-work goods.",
    "challan-itc-reversal": "An e-way-bill-only challan moving B2B goods — an ITC reversal.",
    "challan-itc-reversal-source-marker": "A Challan with EWBCustom1=ZFC and a live EWB is an ITC reversal, including OTH transaction types.",
    "challan-jobwork-source-marker": "A Challan with EWBCustom1=YSME and a live EWB is the source report's Jobwork exception, even when its portal transaction type is EXPWP.",
    "missing-einvoice-source": "GST evidence exists but the required E-Invoice date/status evidence is absent; only GST and any live EWB amount is reported.",
    "missing-ewb-source": "GST/E-Invoice evidence exists but the EWB date/number/status evidence is absent; the populated EWB amount is shown for validation and the row is highlighted.",
    "matched-amounts-ewb-evidence-missing": "GST or E-Invoice evidence exists, and the three supplied taxable amounts agree within Rs 10. The row is counted as All Field Ok; the drill-down still identifies the missing EWB bill/date evidence.",
    "challan-ewb": "A challan with its e-way bill raised.",
    "challan-dispatch-pending": "A challan whose goods are not yet covered by an e-way bill.",
    "ewb-only-jobwork": "Present only on the e-way bill portal, moving job-work goods.",
    "ewb-only": "Present only on the e-way bill portal, with nothing to reconcile it against.",
    "note": "A credit or debit note, which does not move goods.",
    "export": "An export supply.",
    "all-three-match": "All three sources carry it and their taxable values agree.",
    "services": "A service (HSN 99xx or source billing marker 9000/ZSER), which has nothing to move.",
    "scrap": "Described as waste, so no e-way bill is expected.",
    "consignment": "A consignment document, where no e-way bill is expected.",
    "below-threshold": "The tax-inclusive invoice value is below the Rs 50,000 e-way bill threshold, so none is required.",
    "material-on-dc": "Invoiced material issued on a delivery challan.",
    "invoice-dispatch-pending": "An invoice above the e-way bill threshold with no e-way bill raised.",
    "einv-na": "Filed in GSTR-1 with an e-way bill, and no e-invoice was required.",
    "unclassified": "No rule matched this shape. Usually a billing code the master does not cover yet.",
}


def explain(rule_id):
    """The sentence behind a rule id, or a neutral fallback."""
    return RULE_EXPLANATIONS.get(rule_id, "Classified by the standard rules.")


# ── convenience wrappers ─────────────────────────────────────────────────────

def _record_values(record):
    values = {column: getattr(record, column, None) for column in schema.ALL_COLUMNS}
    values["ManualReason"] = record.ManualReason
    values["ReasonRemark"] = record.ReasonRemark
    values["Segment"] = record.Segment
    values["Gstr1Section"] = record.Gstr1Section
    values["Health"] = record.Health
    return values


def classify_record(record, rules=None, sales_types=None, netted=None,
                    fingerprint=None):
    """Classify a ``ReconRecord`` in place. Returns the derived dict.

    Pass ``netted`` from the bulk pre-pass when classifying many records; one
    at a time (the edit drawer, a save), ``_lookup_netted`` queries this
    record's partners from the database.

    ``fingerprint`` is the version-stamp to attach to the record. A caller
    inside a batch (``_run_rerun``, the importer) computes it once and reuses
    it; one-at-a-time callers may omit it and this stamps the current one.
    """
    values = _record_values(record)
    if netted is None:
        netted = _lookup_netted(values)
    derived = classify_values(values, rules, sales_types=sales_types,
                              netted=netted)
    for key, value in derived.items():
        setattr(record, key, value)
    record.RulesVersion = fingerprint or rules_fingerprint()
    return derived


def explain_record(record, rules=None, sales_types=None, netted=None):
    """``(derived, context)`` — the verdict, and how it was reached.

    Used by the document detail modal, which exists to answer "why does this
    row say that". Re-running the classifier for one record is cheap and means
    the explanation is produced by the rules themselves rather than by a second
    description of them that could fall out of step.
    """
    values = _record_values(record)
    if netted is None:
        netted = _lookup_netted(values)
    ctx = Context(values={})
    derived = classify_values(values, rules, context=ctx,
                              sales_types=sales_types, netted=netted)
    return derived, ctx


def _lookup_netted(values):
    """``{identity}`` or ``set()`` — does this one row net against a DB partner?

    Only an EINV-only candidate is worth asking about: GST already carries the
    row means it is not INVOICE CANCELLED either way. For a candidate, pulls the
    other candidates in its ``(entity, bill-to, |value|)`` group from the
    database, totals the signed EINV taxable figures, and returns a set
    containing this row's identity when the sum sits inside the tolerance.
    """
    if not _is_einv_only_candidate(values):
        return set()
    group_key = _netting_group_key(values)
    entity, bill_to, abs_val = group_key
    if not entity or not bill_to:
        return set()

    from django.db.models import Q
    from .models import ReconRecord
    candidates = ReconRecord.objects.filter(
        EntityGstin=entity, IsDeleted=False,
    ).filter(
        Q(EINVBillToGstin=bill_to) | Q(GSTBillToGstin=bill_to)
    )
    group_rows = []
    for candidate in candidates.iterator(chunk_size=500):
        c_vals = _record_values(candidate)
        if not _is_einv_only_candidate(c_vals):
            continue
        if _netting_group_key(c_vals) != group_key:
            continue
        group_rows.append(c_vals)

    # The row under consideration may already be in the queryset (an edit
    # replay) or it may not (a fresh classify before save). Make sure it is
    # present exactly once so the sum sees its own figure.
    identity = _identity(values)
    if not any(_identity(row) == identity for row in group_rows):
        group_rows.append(values)
    if len(group_rows) < 2:
        return set()

    total = sum((_signed_einv(row) for row in group_rows), ZERO)
    if abs(total) > AMOUNT_TOLERANCE:
        return set()
    return {_identity(row) for row in group_rows}


def load_sales_types():
    """``{CODE: SalesTypeRule}`` from the sales-type master table.

    Falls back to the shipped seed when the table is empty or not yet
    migrated, so the classifier is usable from a test or a shell before the
    first migration runs.
    """
    from .models import ReconSalesType
    from .sales_types import seed_rules

    try:
        rows = list(ReconSalesType.objects.filter(is_active=True))
    except Exception:
        rows = []
    if not rows:
        return {code.upper(): rule for code, rule in seed_rules().items()}
    return {row.code.upper(): row.as_rule() for row in rows}


def load_masters():
    """Both masters, as keyword arguments for ``classify_*``.

    One call so a caller cannot load one master and forget the other::

        classify_record(record, **load_masters())
    """
    return {"rules": load_rules(), "sales_types": load_sales_types()}


# ── stale-rules guard ────────────────────────────────────────────────────────
#
# A row is classified by whatever classify.py + billing_types.py + sales_types.py
# said at the moment the row was last touched, plus the active master rows and
# the B2CL threshold. If any of those move afterwards and nobody re-runs the
# rules, the summary silently keeps counting rows under their older verdicts —
# the whole reason the business team now does "Re-run rules" by hand after a
# master edit. The fingerprint lets the rest of the module notice when that gap
# is open and warn before an export carries a stale number out of the system.
#
# The source part of the fingerprint is cached per process — the files do not
# change under a running Django — and the master/threshold part is read fresh
# every call so a saved billing-type row shows up in the next fingerprint.

_SOURCE_FILES_FOR_FINGERPRINT = ("classify.py", "billing_types.py", "sales_types.py")
_CACHED_SOURCE_DIGEST = None


def _source_digest():
    """SHA-256 over the three source files that drive the rules.

    Cached: the files do not change inside one process. A ``settings.DEBUG``
    reloader restart gets a fresh digest on the next import, which is exactly
    when it should.
    """
    global _CACHED_SOURCE_DIGEST
    if _CACHED_SOURCE_DIGEST is not None:
        return _CACHED_SOURCE_DIGEST
    hasher = hashlib.sha256()
    here = os.path.dirname(os.path.abspath(__file__))
    for name in _SOURCE_FILES_FOR_FINGERPRINT:
        path = os.path.join(here, name)
        try:
            with open(path, "rb") as handle:
                hasher.update(handle.read())
        except OSError:
            # A missing file is itself part of the fingerprint — note it rather
            # than silently matching every other process.
            hasher.update(f"<missing:{name}>".encode("utf-8"))
        hasher.update(b"\x1f")
    _CACHED_SOURCE_DIGEST = hasher.hexdigest()
    return _CACHED_SOURCE_DIGEST


def _master_digest():
    """A short digest of the fields the classifier actually reads off a master row.

    Deliberately not every column: ``updated_at``, ``description`` and
    ``notes`` do not change a verdict and would flip the fingerprint on an
    editorial save that classified rows should not be made stale by. Only
    classifier-relevant fields count.
    """
    hasher = hashlib.sha256()

    from .models import ReconBillingType, ReconReasonRule, ReconSalesType

    try:
        billing = list(ReconBillingType.objects.order_by("code").values_list(
            "code", "doc_type", "gst_applicable", "einv_applicable",
            "ewb_applicable", "final_remark", "pending_remark", "health",
            "is_active"))
    except Exception:
        billing = []
    for row in billing:
        hasher.update(repr(row).encode("utf-8"))
        hasher.update(b"\x1e")

    hasher.update(b"\x1d")

    try:
        sales = list(ReconSalesType.objects.order_by("code").values_list(
            "code", "gstr1_section", "is_export", "is_b2c", "is_active"))
    except Exception:
        sales = []
    for row in sales:
        hasher.update(repr(row).encode("utf-8"))
        hasher.update(b"\x1e")

    hasher.update(b"\x1d")

    # Portal-authored reason rules — a saved rule moves a row's verdict, so a
    # save moves the fingerprint and the dashboard surfaces the stale guard.
    try:
        reason_rules = list(ReconReasonRule.objects.order_by("priority", "name")
                            .values_list(
                                "priority", "name", "is_active",
                                "billing_type_code", "document_type",
                                "presence_mask", "gstr1_section_in",
                                "gst_txn_type", "is_credit_note", "gst_value_sign",
                                "condition_expr", "segment", "gstr1_section", "reason_remark",
                                "health"))
    except Exception:
        reason_rules = []
    for row in reason_rules:
        hasher.update(repr(row).encode("utf-8"))
        hasher.update(b"\x1e")

    hasher.update(b"\x1d")
    # The B2CL threshold is a classifier knob too — a change moves rows between
    # B2CS and B2CL on the next re-run.
    hasher.update(str(b2cl_threshold()).encode("utf-8"))

    return hasher.hexdigest()


def rules_fingerprint():
    """SHA-256 of everything that decides a row's verdict.

    Stored on each record as ``RulesVersion`` the moment the row is classified,
    so a row's version staying equal to this value is proof the rules in
    front of the user are the ones the row was labelled under.

    Not stable across releases — that is the whole point. A hex string, 64
    chars, fits the ``CharField(max_length=64)`` on the model.
    """
    hasher = hashlib.sha256()
    hasher.update(_source_digest().encode("utf-8"))
    hasher.update(b"\x1c")
    hasher.update(_master_digest().encode("utf-8"))
    return hasher.hexdigest()


def stale_count(queryset=None):
    """How many rows in ``queryset`` carry an older classifier's label.

    A row is stale when its ``RulesVersion`` is anything other than the
    current fingerprint — including NULL, which is what every row carried
    before this field existed and what a row carries after the field is wiped
    by a bulk edit. Pinned rows (``ManualReason=True``) are excluded: a
    human decision is not stale because the rules changed around it.

    ``None`` means "every stored non-deleted record".
    """
    from .models import ReconRecord

    if queryset is None:
        queryset = ReconRecord.objects.filter(IsDeleted=False)
    current = rules_fingerprint()
    return (queryset.filter(ManualReason=False)
            .exclude(RulesVersion=current)
            .count())


def load_rules():
    """``{CODE: BillingTypeRule}`` from the billing-type master table.

    Falls back to the shipped seed if the table has not been migrated yet, so
    the classifier is usable from a test or a shell before the first migration
    runs. Keys are upper-cased because the export's own casing is not
    guaranteed.
    """
    from .billing_types import seed_rules
    from .models import ReconBillingType

    try:
        rows = list(ReconBillingType.objects.filter(is_active=True))
    except Exception:
        rows = []
    if not rows:
        return {code.upper(): rule for code, rule in seed_rules().items()}
    return {row.code.upper(): row.as_rule() for row in rows}
