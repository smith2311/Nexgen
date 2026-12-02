"""
Global Service Procurement — the Category Head master, read side
─────────────────────────────────────────────────────────────────────────────
What the Domestic upload asks of GspCategoryMaster:

    names(module)          every valid Category Head, as the master spells it
    suggestions(value, …)  the closest names to a misspelt one

A value matches the master when it is the same name ignoring case and
spacing ("event  management" is "Event Management"); the row is then stored
with the master's spelling, so the dashboard groups it with the rest. Anything
else is a candidate for correction, and ``suggestions`` ranks the master names
it most resembles — "Mainteance" offers "Maintenance".

An empty master checks nothing. The first upload into a fresh environment
would otherwise reject every row; the Category Master screen can be filled
from the existing records in one click instead (see views_api).
"""
import difflib
import re

from ..models import GspCategoryMaster

_WS = re.compile(r"\s+")

# How alike two names must be for one to be offered as the other's
# correction. 0.6 is difflib's own default and catches a dropped or swapped
# letter in a short word ("Mainteance", "Marketng") without offering
# "Marketing" for "Maintenance".
CUTOFF = 0.6
LIMIT = 3


def key(value):
    """Comparison form: whitespace collapsed, case folded."""
    return _WS.sub(" ", str(value or "")).strip().casefold()


def names(module="domestic"):
    return list(GspCategoryMaster.objects
                .filter(module=module)
                .order_by("name")
                .values_list("name", flat=True))


def suggestions(value, choices, limit=LIMIT):
    """
    The master names ``value`` most resembles, best first.

    Compared on the folded form so case never decides a match, then mapped
    back to the master's own spelling.
    """
    folded = {}
    for name in choices:
        folded.setdefault(key(name), name)
    hits = difflib.get_close_matches(key(value), list(folded), n=limit,
                                     cutoff=CUTOFF)
    return [folded[h] for h in hits]
