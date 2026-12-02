"""Context for the One Meril GPT drawer on screens other than Bid Analytics.

Commercial DB and Bid Analytics render the drawer
(templates/vendorlink/_bid_analytics_gpt_widget.html) from their full
analytics context. Every other VendorLink screen that offers Meril GPT --
bid compare, evaluation, bid detail, the analytics dashboard -- includes it
through templates/vendorlink/_merilgpt.html, which reads ``mgpt`` from here.

The numbers come from views._bid_analytics_context, the same function
merilgpt_ask uses to decide what the model reads, so the drawer's
"Reading N requests · N bids · N vendors" bar always matches what is sent.
``focus`` narrows both to one request, exactly as ``?focus=`` does on Bid
Analytics.

Everything sits under the single key ``mgpt`` so it can never collide with a
page's own context -- passing analytics keys such as ``currency`` straight into
_ctx() alongside a page's own is what broke Commercial DB's analytics tab.
"""
from types import SimpleNamespace

from django.http import QueryDict

#: The widget's inputs, as _bid_analytics_context names them.
WIDGET_KEYS = (
    "gpt_files", "data", "total_bids_count", "vendor_count", "key_findings",
    "country", "currency", "year", "q", "request_status",
)


def drawer_context(request, focus=None):
    """``{"mgpt": {...}}`` for _merilgpt.html; ``focus`` is a VendorRequest pk."""
    # Function-local: views.py is large and imports widely; keeping this
    # module free of a module-level import of it rules out an import cycle
    # whichever module loads first (the same reason commercial.py does this).
    from .views import _bid_analytics_context

    query = QueryDict("", mutable=True)
    if focus:
        query["focus"] = str(focus)
    analytics = _bid_analytics_context(SimpleNamespace(GET=query, user=request.user))
    mgpt = {key: analytics[key] for key in WIDGET_KEYS}
    mgpt["focus"] = str(focus) if focus else ""
    return {"mgpt": mgpt}
