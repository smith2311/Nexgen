"""Seed the state-wise GSTIN master from the GSTINs already in the records.

Before this table existed, the only place a vertical's GSTIN lived was
``ReconRecord.EntityGstin`` on the uploaded rows themselves. Starting the
master empty would mean every existing vertical resolves to nothing and the
export's GSTIN check has no opinion about any historical row — which reads as
"all clear" rather than "not configured".

So the master is seeded from the data: for every ``CODE_State`` that appears in
the records, the GSTIN that appears on the most rows for it wins. Ties go to
whichever sorts first, purely so the migration is deterministic.

Three things are skipped rather than guessed at, because a wrong row here is
worse than an absent one — an absent row means "no opinion", a wrong row means
every correct invoice in that state is reported as a mismatch:

* a vertical code with no row in ``ReconVerticalMaster``;
* a GSTIN that is not well-formed, or whose state digits contradict the state
  token it was found under;
* a GSTIN already claimed by an earlier (code, state) pair, since one
  registration cannot belong to two verticals.

The reverse is a no-op. Reversing past this point also reverses 0026, which
drops the table and everything in it; deleting rows first would only risk
taking an admin's hand-entered GSTIN with them on the way.
"""
import re
from collections import defaultdict

from django.db import migrations
from django.db.models import Count

# Frozen copies. A migration has to keep meaning what it meant when it ran, so
# it does not import the live regex or state table from the application.
_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")

_STATE_CODES = {
    "jammu and kashmir": 1, "himachal pradesh": 2, "punjab": 3,
    "chandigarh": 4, "uttarakhand": 5, "haryana": 6, "delhi": 7,
    "rajasthan": 8, "uttar pradesh": 9, "bihar": 10, "sikkim": 11,
    "arunachal pradesh": 12, "nagaland": 13, "manipur": 14, "mizoram": 15,
    "tripura": 16, "meghalaya": 17, "assam": 18, "west bengal": 19,
    "jharkhand": 20, "odisha": 21, "chhattisgarh": 22, "madhya pradesh": 23,
    "gujarat": 24, "dadra and nagar haveli and daman and diu": 26,
    "maharashtra": 27, "karnataka": 29, "goa": 30, "lakshadweep": 31,
    "kerala": 32, "tamil nadu": 33, "puducherry": 34,
    "andaman and nicobar islands": 35, "telangana": 36, "andhra pradesh": 37,
    "ladakh": 38,
}

_ALIASES = {
    "AN": 35, "AP": 37, "AR": 12, "AS": 18, "BR": 10, "CG": 22, "CH": 4,
    "CT": 22, "DD": 26, "DL": 7, "DN": 26, "GA": 30, "GJ": 24, "HP": 2,
    "HR": 6, "JH": 20, "JK": 1, "KA": 29, "KL": 32, "LA": 38, "LD": 31,
    "MH": 27, "ML": 17, "MN": 14, "MP": 23, "MZ": 15, "NL": 13, "OD": 21,
    "OR": 21, "PB": 3, "PY": 34, "RJ": 8, "SK": 11, "TG": 36, "TN": 33,
    "TR": 16, "TS": 36, "UK": 5, "UP": 9, "UT": 5, "WB": 19,
}


def _state_code(token):
    value = (token or "").strip()
    if not value:
        return None
    found = _STATE_CODES.get(value.casefold())
    if found is not None:
        return found
    return _ALIASES.get(value.upper())


def seed(apps, schema_editor):
    ReconRecord = apps.get_model("reconciliation", "ReconRecord")
    ReconVerticalMaster = apps.get_model("reconciliation", "ReconVerticalMaster")
    ReconVerticalGstin = apps.get_model("reconciliation", "ReconVerticalGstin")

    verticals = {
        (row.code or "").strip().upper(): row
        for row in ReconVerticalMaster.objects.all()
        if (row.code or "").strip()
    }
    if not verticals:
        return

    # (code, state) → {gstin: row count}. Counted in the database rather than
    # by walking records: this runs against production-sized tables.
    tally = defaultdict(lambda: defaultdict(int))
    rows = (ReconRecord.objects.filter(IsDeleted=False)
            .exclude(EntityName="").exclude(EntityGstin="")
            .values("EntityName", "EntityGstin")
            .annotate(n=Count("id")))
    for row in rows:
        head, _, tail = (row["EntityName"] or "").strip().partition("_")
        code, state = head.strip().upper(), tail.strip()
        gstin = re.sub(r"\s+", "", row["EntityGstin"] or "").upper()
        if not code or not state or code not in verticals:
            continue
        if not _GSTIN_RE.match(gstin):
            continue
        expected = _state_code(state)
        if expected is not None and int(gstin[:2]) != expected:
            continue
        tally[(code, state)][gstin] += row["n"]

    claimed = set(
        ReconVerticalGstin.objects.values_list("gstin", flat=True))
    pending = []
    # Sorted so the result does not depend on dict iteration order when two
    # (code, state) pairs compete for the same GSTIN.
    for (code, state) in sorted(tally):
        counts = tally[(code, state)]
        gstin = sorted(counts, key=lambda value: (-counts[value], value))[0]
        if gstin in claimed:
            continue
        claimed.add(gstin)
        pending.append(ReconVerticalGstin(
            vertical=verticals[code], state=state, gstin=gstin, is_active=True))

    ReconVerticalGstin.objects.bulk_create(pending, ignore_conflicts=True)


def unseed(apps, schema_editor):
    """Nothing to undo — see the module docstring."""


class Migration(migrations.Migration):

    dependencies = [
        ("reconciliation", "0026_vertical_gstin_and_uploader_role"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
