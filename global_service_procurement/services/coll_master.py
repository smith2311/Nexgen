"""
Global Service Procurement — the Coll. No. master, read side
─────────────────────────────────────────────────────────────────────────────
One place that answers the three questions everything else asks about a
Collective Number:

    numbers()    which codes exist          -> the upload validator
    name_map()   whose code is it           -> the filter bar, the dashboard
    options()    the whole list, in order   -> the Coll. No. dropdown

GspUserMaster is the master. ``objects`` is the active-only manager
(AuditSoftDeleteModel), so a soft-deleted mapping row stops naming and stops
validating on the same request it is deleted — which is the point of deleting
it.

CASE
A Collective Number is a hand-typed code, and the register carries "hkp" where
the master carries "HKP". Every lookup here is therefore keyed on the
UPPERCASED, stripped code, exactly as roles.scope_domestic_queryset compares
them with ``iexact``. Nothing in this module compares two codes any other way.

The names are for reading, never for filtering: the value that travels to the
API and into a query is always the bare code, and the name is decoration the
browser adds. That keeps a bookmarked ``?coll_no=HKP`` working after someone
is renamed in the master.
"""
from ..models import GspUserMaster

# Between a code and the name shown beside it. One constant so the filter
# dropdown, the dashboard table and the editor's <option> all read alike.
JOINER = " — "


def _rows():
    return (GspUserMaster.objects
            .order_by("collective_number")
            .values("collective_number", "name"))


def name_map():
    """
    ``{UPPERCASED collective number: name}``, for labelling a code someone is
    about to read.

    Codes with no name against them are simply absent, so a caller's
    ``.get()`` falls back to showing the bare code rather than "HKP — ".
    """
    out = {}
    for row in _rows():
        code = (row["collective_number"] or "").strip()
        name = (row["name"] or "").strip()
        if code and name:
            out.setdefault(code.upper(), name)
    return out


def numbers():
    """
    Every Collective Number that exists, UPPERCASED — the set the upload
    validator checks a sheet's Coll. No. column against.

    Built from the codes rather than from name_map(), because a mapping row
    with a code and no name is still a valid Collective Number: the upload
    asks "does this code exist", not "do we know whose it is".
    """
    out = set()
    for row in _rows():
        code = (row["collective_number"] or "").strip()
        if code:
            out.add(code.upper())
    return out


def label(code, names=None):
    """
    "HKP — Hetal Keyur Patel", or just "HKP" when nobody is mapped to it.

    Pass ``names`` (a name_map() result) when labelling more than one code, so
    a list of two hundred does not run two hundred queries.
    """
    code = (code or "").strip()
    if not code:
        return ""
    if names is None:
        names = name_map()
    name = names.get(code.upper())
    return code + JOINER + name if name else code


def options():
    """
    The whole master as ``[{value, name, label}]``, in code order — what the
    Coll. No. editor's dropdown is built from.

    ``value`` is what gets saved and is the code exactly as the master spells
    it; ``label`` is what the option reads. Deliberately the full master and
    not the distinct codes in the register: the point of the dropdown is to
    reassign a row to a colleague, including one who has no rows yet.
    """
    out = []
    for row in _rows():
        code = (row["collective_number"] or "").strip()
        if not code:
            continue
        name = (row["name"] or "").strip()
        out.append({
            "value": code,
            "name": name,
            "label": code + JOINER + name if name else code,
        })
    return out
