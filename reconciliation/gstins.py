"""
reconciliation/gstins.py — the state-wise GSTIN a vertical files under.
=============================================================================
A vertical is a parent code — ``MHPL`` — and it is registered separately in
every state it operates in. So "the GSTIN for MHPL" is not a question with one
answer; "the GSTIN for MHPL in Gujarat" is. That is the whole reason
``ReconVerticalMaster`` does not carry a GSTIN column and
:class:`~reconciliation.models.ReconVerticalGstin` exists instead.

The join between the two sides is the ``CODE_State`` string the dump writes
into ``ReconRecord.EntityName`` — ``MHPL_GJ``, ``MHPL_Delhi``. ``states.py``
explains at length why that token is the source's own spelling rather than a
canonical name; everything here follows the same rule, matching the state
case-insensitively and never rewriting it.

── What this is for ────────────────────────────────────────────────────────
Two things, and they are different:

* **Resolution** — :func:`master_gstin` answers "which GSTIN does this row
  belong to", from the master rather than from the row itself.
* **Verification** — :func:`gstin_mismatch` compares that answer against the
  ``EntityGstin`` the dump supplied. The uploaded value is data; the master is
  what the filing team maintains. A disagreement is a finding, which is why it
  reaches the export's Error sheet rather than silently overwriting anything.

Nothing here mutates a record. A GSTIN on an uploaded row stays exactly as the
source wrote it.
"""
import re

from django.core.exceptions import ValidationError

from . import states

#: ``24AAHCM1404G1ZZ`` — two state digits, the PAN, an entity number, a literal
#: ``Z``, then a checksum character. Anchored and case-sensitive on purpose:
#: callers normalise with :func:`normalise` first, so anything reaching here in
#: lower case has skipped a step.
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")

GSTIN_LENGTH = 15


def normalise(value):
    """Upper-case and strip a GSTIN. Internal spaces are removed too.

    People paste these out of letters and spreadsheets, where they arrive
    grouped (``24 AAHCM1404G 1ZZ``). Rejecting that as malformed would be
    technically right and practically useless.
    """
    return re.sub(r"\s+", "", (value or "")).upper()


def validate(gstin, state=""):
    """Return a clean GSTIN, or raise ``ValidationError`` saying what is wrong.

    When ``state`` is a token this module can place (see
    :func:`states.state_code_for`), the GSTIN's first two digits are checked
    against it. That catches the mistake this master makes easiest — pasting
    the Gujarat registration into the Delhi row — which no amount of format
    validation would notice, because both are perfectly well-formed GSTINs.

    An unrecognised state token skips the cross-check rather than failing it.
    The dump decides the vocabulary, not this module.
    """
    value = normalise(gstin)
    if not value:
        raise ValidationError("Enter a GSTIN.")
    if len(value) != GSTIN_LENGTH:
        raise ValidationError(
            f"A GSTIN is {GSTIN_LENGTH} characters; this one is {len(value)}.")
    if not GSTIN_RE.match(value):
        raise ValidationError(
            "That does not look like a GSTIN. The format is two state digits, "
            "a PAN, an entity number, Z, and a checksum character — for "
            "example 24AAHCM1404G1ZZ.")

    expected = states.state_code_for(state)
    if expected is not None and int(value[:2]) != expected:
        actual = states.GST_STATE_CODES.get(int(value[:2]))
        belongs = f" — {value[:2]} is {actual}" if actual else ""
        raise ValidationError(
            f"This GSTIN starts with {value[:2]}, so it is not registered in "
            f"{states.state_label(state)}{belongs}. Check the state or the GSTIN.")
    return value


# ── resolution ──────────────────────────────────────────────────────────────

def split_entity_name(entity_name):
    """``MHPL_GJ`` → ``("MHPL", "GJ")``; ``MHPL`` → ``("MHPL", "")``."""
    head, _, tail = (entity_name or "").strip().partition("_")
    return head.strip().upper(), tail.strip()


def gstin_index(codes=None):
    """``{(code, state.casefold()): (gstin, ...)}`` for every active master row.

    A tuple, because one vertical can be registered more than once in a state
    — a second registration, an SEZ unit. Built once and handed to a loop
    rather than queried per record: the export walks tens of thousands of rows
    and the master is a few dozen. ``codes`` narrows the query when the caller
    already knows the verticals in scope.
    """
    from .models import ReconVerticalGstin

    queryset = ReconVerticalGstin.objects.filter(is_active=True)
    if codes is not None:
        queryset = queryset.filter(vertical__code__in=list(codes))
    index = {}
    for code, state, gstin in queryset.values_list("vertical__code", "state", "gstin"):
        if code and state and gstin:
            key = (code.strip().upper(), state.strip().casefold())
            index.setdefault(key, set()).add(normalise(gstin))
    return {key: tuple(sorted(values)) for key, values in index.items()}


def master_gstins(entity_name, index=None):
    """Every GSTIN the master registers for one ``CODE_State`` value, or ``()``.

    Empty means "the master cannot answer this" — an EntityName with no state
    half, a state nobody has registered yet, or a vertical with no GSTINs
    maintained. Every one of those is a legitimate state for the data to be in,
    so callers treat an empty answer as "no opinion" and never as a mismatch.
    """
    code, state = split_entity_name(entity_name)
    if not code or not state:
        return ()
    if index is None:
        index = gstin_index(codes=[code])
    value = index.get((code, state.casefold()), ())
    # An index built the old way held one string per state.
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(value)


def master_gstin(entity_name, index=None):
    """The master's GSTIN(s) for one ``CODE_State`` value, for display.

    Two registrations in one state read ``"24AAA…, 24BBB…"``; none reads ``""``.
    Compare with :func:`master_gstins`, never by parsing this string.
    """
    return ", ".join(master_gstins(entity_name, index=index))


def gstin_mismatch(entity_name, entity_gstin, index=None):
    """``(expected, found)`` when the row disagrees with the master, else None.

    A row matches when its GSTIN is *any* of the state's registrations — an
    invoice from the SEZ unit is not an error because the master also lists
    the main registration. Both sides have to be present for this to mean
    anything: a row with no GSTIN is a missing-data problem the classifier
    already reports, and a state with no master row is covered above.
    """
    expected = master_gstins(entity_name, index=index)
    found = normalise(entity_gstin)
    if not expected or not found:
        return None
    if found in expected:
        return None
    return ", ".join(expected), found
