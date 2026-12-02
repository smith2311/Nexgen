"""3PL Consignment — the page. Everything on it is drawn from the API (api.py)."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from .access import can_access


@login_required
@require_http_methods(["GET"])
def home(request):
    """Shipments, documents, stock and ageing of 3PL-consigned stock, country by country."""
    if not can_access(request.user):
        raise PermissionDenied
    return render(request, "threepl_consignment/index.html", {"page_title": "3PL Consignment"})
