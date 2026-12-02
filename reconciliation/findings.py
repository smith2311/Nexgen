"""
reconciliation/findings.py — what is wrong with one row, stated once.
=============================================================================
The classifier answers "which bucket does this document belong in" and writes
a Reason Remark. That is the right answer for filing, and the wrong shape for
two of the things the export has to produce: a per-line OK/error column, and a
consolidated error list with a **field** and a **reason** against each entry.

A Reason Remark is one sentence covering the whole row. "Amount Mismatch" does
not say which of the three amounts disagrees, and a row can be a GSTIN mismatch
*and* an amount mismatch at once — one remark cannot carry both. So this module
takes the record and returns zero or more :class:`Finding` objects, each naming
the field it is about.

── Deliberately not a second classifier ────────────────────────────────────
Nothing here decides a Segment, a GSTR-1 section or a Reason Remark, and
nothing here is written back to the record. Every judgement either repeats what
``classify.py`` already concluded (``Health``, ``ReasonRemark``) or compares
the row against the Vertical Master (``gstins.py``). If this module and the
classifier ever disagree about whether a row is clean, the classifier is right
by definition and this is the bug.

── On noise ────────────────────────────────────────────────────────────────
Per-source findings are raised only for rows the classifier already considers
unhealthy. A document can legitimately be "All Field Ok" with no e-way bill
evidence in the file — ``exports._ewb_evidence`` explains that case at length —
and listing every one of those as an error would produce an Error sheet longer
than the data, which is the same as producing no Error sheet at all.
"""
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from . import gstins
from .classify import AMOUNT_TOLERANCE, SOURCE_LABELS, SOURCES, source_present

# ── severities, worst first ─────────────────────────────────────────────────

ERROR = "ERROR"
WARNING = "WARNING"
OK = "OK"

_RANK = {ERROR: 2, WARNING: 1, OK: 0}

#: ``Health`` on the record maps straight onto a severity. The classifier's
#: three-way verdict is the authority on whether a row is clean; this module
#: only adds detail underneath it.
HEALTH_SEVERITY = {"bad": ERROR, "warn": WARNING, "ok": OK}

# ── finding types ───────────────────────────────────────────────────────────

UNCLASSIFIED = "Unclassified"
CLASSIFICATION = "Classification exception"
SOURCE_MISSING = "Source missing"
AMOUNT_MISMATCH = "Amount mismatch"
GSTIN_MISMATCH = "GSTIN mismatch"


class Finding(NamedTuple):
    """One thing wrong with one document."""

    kind: str
    field: str
    reason: str
    severity: str


_AMOUNT_FIELD = {
    "GST": "GSTDocumentTaxableValue",
    "EINV": "EINVDocumentTaxableValue",
    "EWB": "EWBDocumentTaxableValue",
}


def _text(record, column):
    return str(getattr(record, column, "") or "").strip()


def _decimal(value):
    if value is None:
        return None
    try:
        return value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def record_findings(record, index=None):
    """Every finding against one record, worst first.

    ``index`` is a prepared :func:`gstins.gstin_index` mapping. Pass it when
    walking a queryset — without it each record would query the master again.
    """
    health = _text(record, "Health").casefold()
    severity = HEALTH_SEVERITY.get(health, OK)
    remark = _text(record, "ReasonRemark")
    found = []

    if not remark:
        found.append(Finding(
            UNCLASSIFIED, "ReasonRemark",
            "This document carries no reason remark, so it has not been "
            "classified. Re-run the reason rules.", ERROR))
    elif severity is not OK:
        found.append(Finding(CLASSIFICATION, "ReasonRemark", remark, severity))

    mismatch = gstins.gstin_mismatch(
        _text(record, "EntityName"), _text(record, "EntityGstin"), index=index)
    if mismatch:
        expected, actual = mismatch
        found.append(Finding(
            GSTIN_MISMATCH, "EntityGstin",
            f"The document is filed under {actual}, but the Vertical Master "
            f"registers {_text(record, 'EntityName')} as {expected}.", ERROR))

    # Per-source and amount detail only for rows already flagged — see the
    # module docstring on noise.
    if severity is not OK:
        values = {column: getattr(record, column, None) for column in (
            "GstDocumentDate", "EINVDocumentDate", "EINVDocumentStatus",
            "EWBDocumentDate", "EWBDocumentStatus", "EwbNumber",
            "EWBCancelledReason", "EWBPushStatus",
            "GSTDocumentTaxableValue", "EINVDocumentTaxableValue",
            "EWBDocumentTaxableValue")}
        for source in SOURCES:
            if not source_present(values, source):
                found.append(Finding(
                    SOURCE_MISSING, _AMOUNT_FIELD[source],
                    f"No {SOURCE_LABELS[source]} evidence for this document.",
                    severity))

        gap = _decimal(getattr(record, "MaxGap", None))
        if gap is not None and abs(gap) > AMOUNT_TOLERANCE:
            amounts = ", ".join(
                f"{SOURCE_LABELS[source]} "
                f"{_decimal(getattr(record, _AMOUNT_FIELD[source], None)) or 0:,.2f}"
                for source in SOURCES)
            found.append(Finding(
                AMOUNT_MISMATCH, "MaxGap",
                f"The three taxable amounts differ by {gap:,.2f} ({amounts}).",
                ERROR))

    found.sort(key=lambda finding: -_RANK[finding.severity])
    return found


def record_status(record, index=None, findings=None):
    """``(severity, detail)`` — the last column of the validation sheet.

    ``OK`` with an empty detail is a clean row. Anything else carries the worst
    severity found and a single line naming every problem, because the
    validation sheet has one cell per document and a filing team reads down it.
    """
    if findings is None:
        findings = record_findings(record, index=index)
    if not findings:
        return OK, ""
    worst = max(findings, key=lambda finding: _RANK[finding.severity]).severity
    return worst, " · ".join(
        f"{finding.kind}: {finding.reason}" for finding in findings)
