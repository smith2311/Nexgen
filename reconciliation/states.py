"""
reconciliation/states.py — the state half of a vertical name.
=============================================================================

A vertical is written ``CODE_State`` and that string is not decoration: it is
stored on every record as ``ReconRecord.EntityName`` and it is what scopes a
person's data access. So the state token has to match the GST dump exactly.

That is the whole reason this is not just a list of Indian states. The dump in
use writes some states in full and others abbreviated — ``MHPL_Delhi`` and
``MHPL_Haryana`` sit beside ``MHPL_GJ``, ``MHPL_MH``, ``MHPL_TN`` and
``MHPL_WB``. Offering a tidy "Gujarat" would produce ``MHPL_Gujarat``, which
matches no record at all: the vertical would be created, assigned to people,
and quietly scope them to nothing.

So the dropdown is built in two groups:

* **In your data** — the tokens that already appear in the records and in the
  master. Picking one of these is always safe.
* **Other Indian states & union territories** — the standard list, for a state
  that genuinely has no rows yet. Correct the day the dump starts using a
  different spelling, which is why the first group exists at all.

``logistics_performance.StateMaster`` is the platform's state master and was
the reference for the canonical list below. It is deliberately not imported:
it is empty in this deployment, it is soft-deletable, and reconciliation
should not fail to render a dropdown because another module's table is in a
particular state.
"""

#: The 28 states and 8 union territories, as the platform's State & Zone
#: Master names them. Used only for states not yet present in the data.
INDIAN_STATES = (
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
    "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
    "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya",
    "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim",
    "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand",
    "West Bengal",
    # Union territories
    "Andaman and Nicobar Islands", "Chandigarh",
    "Dadra and Nagar Haveli and Daman and Diu", "Delhi", "Jammu and Kashmir",
    "Ladakh", "Lakshadweep", "Puducherry",
)

IN_USE_LABEL = "In your data"
OTHER_LABEL = "Other Indian states & union territories"

#: GST state code → canonical state name. The first two digits of a GSTIN are
#: this code (``classify.entity_state_code`` already reads them), so the map is
#: what lets the Vertical Master refuse a Gujarat GSTIN filed under Delhi.
GST_STATE_CODES = {
    1: "Jammu and Kashmir", 2: "Himachal Pradesh", 3: "Punjab",
    4: "Chandigarh", 5: "Uttarakhand", 6: "Haryana", 7: "Delhi",
    8: "Rajasthan", 9: "Uttar Pradesh", 10: "Bihar", 11: "Sikkim",
    12: "Arunachal Pradesh", 13: "Nagaland", 14: "Manipur", 15: "Mizoram",
    16: "Tripura", 17: "Meghalaya", 18: "Assam", 19: "West Bengal",
    20: "Jharkhand", 21: "Odisha", 22: "Chhattisgarh", 23: "Madhya Pradesh",
    24: "Gujarat", 26: "Dadra and Nagar Haveli and Daman and Diu",
    27: "Maharashtra", 29: "Karnataka", 30: "Goa", 31: "Lakshadweep",
    32: "Kerala", 33: "Tamil Nadu", 34: "Puducherry",
    35: "Andaman and Nicobar Islands", 36: "Telangana", 37: "Andhra Pradesh",
    38: "Ladakh",
}

#: The abbreviations the GST dump actually uses, alongside the full names.
#:
#: This exists for the same reason the whole module does: the dump writes
#: ``MHPL_GJ`` and ``MHPL_Delhi`` in the same file, so a state token is whatever
#: the source happens to spell, not a value from a tidy list. Both spellings
#: have to resolve to the same GST state code or the cross-check below would
#: reject perfectly good rows.
#:
#: Unknown tokens resolve to None and the cross-check is skipped — a state this
#: does not recognise is a reason to stay quiet, not a reason to block a save.
_STATE_ALIASES = {
    "AN": 35, "AP": 37, "AR": 12, "AS": 18, "BR": 10, "CG": 22, "CH": 4,
    "CT": 22, "DD": 26, "DL": 7, "DN": 26, "GA": 30, "GJ": 24, "HP": 2,
    "HR": 6, "JH": 20, "JK": 1, "KA": 29, "KL": 32, "LA": 38, "LD": 31,
    "MH": 27, "ML": 17, "MN": 14, "MP": 23, "MZ": 15, "NL": 13, "OD": 21,
    "OR": 21, "PB": 3, "PY": 34, "RJ": 8, "SK": 11, "TG": 36, "TN": 33,
    "TR": 16, "TS": 36, "UK": 5, "UP": 9, "UT": 5, "WB": 19,
}

_BY_NAME = {name.casefold(): code for code, name in GST_STATE_CODES.items()}


def state_code_for(token):
    """The GST state code for a state token, or None if it is unrecognised.

    Accepts either half of the vocabulary the dump mixes: a full name
    (``Delhi``, ``West Bengal``) or the two-letter abbreviation (``GJ``,
    ``MH``). Returning None rather than raising is deliberate — see
    ``_STATE_ALIASES``.
    """
    value = (token or "").strip()
    if not value:
        return None
    by_name = _BY_NAME.get(value.casefold())
    if by_name is not None:
        return by_name
    return _STATE_ALIASES.get(value.upper())


def state_label(token):
    """``GJ`` → ``GJ (Gujarat)``; an unrecognised token is returned as-is.

    The master stores the dump's own token because that is what matches the
    records. Showing the full name beside it is how an admin can tell at a
    glance that they picked the state they meant.
    """
    value = (token or "").strip()
    code = state_code_for(value)
    if code is None:
        return value
    name = GST_STATE_CODES[code]
    return value if value.casefold() == name.casefold() else f"{value} ({name})"


def tokens_in_use():
    """Every state token that already appears in the data or the master.

    Read from both sides on purpose. The master is the list an admin curates;
    the records are what the dumps actually contain. A token can be in one
    without the other — a vertical added but never uploaded to, or a dump
    carrying a state nobody has registered yet — and both belong in the group
    that is safe to pick.
    """
    from .models import ReconRecord, ReconVerticalMaster

    found = set()
    names = (ReconRecord.objects.exclude(EntityName="")
             .values_list("EntityName", flat=True).distinct())
    for name in names:
        if "_" in name:
            state = name.split("_", 1)[1].strip()
            if state:
                found.add(state)
    for state in ReconVerticalMaster.objects.values_list("state", flat=True):
        if state and state.strip():
            found.add(state.strip())
    return sorted(found, key=str.casefold)


def grouped_options():
    """``[(group label, [state, ...]), ...]`` for the Vertical Master dropdown.

    A token already in the data is never repeated in the second group, so each
    option appears once and the first group is unambiguously "these are known
    to work".
    """
    in_use = tokens_in_use()
    known = {state.casefold() for state in in_use}
    others = [state for state in INDIAN_STATES if state.casefold() not in known]

    groups = []
    if in_use:
        groups.append((IN_USE_LABEL, in_use))
    groups.append((OTHER_LABEL, others))
    return groups


def codes_in_use():
    """The vertical codes already registered, for the code box's suggestions."""
    from .models import ReconVerticalMaster
    codes = {code.strip() for code in
             ReconVerticalMaster.objects.values_list("code", flat=True)
             if code and code.strip()}
    return sorted(codes, key=str.casefold)
