import logging
import os
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from . import engine, export, parsing
from .access import can_access, is_admin
from .forms import RunForm
from .models import ReconciliationRun, RunLine

logger = logging.getLogger(__name__)

PAGE_SIZE = 100
RECENT_RUNS = 25

#: What each report needs, for the column guide on the dashboard.
COLUMN_GUIDE = (
    {
        "icon": "fa-file-invoice", "label": "Sales Register",
        "required": ["Invoice / document number", "Net amount"],
        "optional": ["Invoice date", "Customer", "Document type (a credit note is taken as negative)"],
    },
    {
        "icon": "fa-book", "label": "General Ledger",
        "required": ["Account code", "Debit", "Credit"],
        "optional": ["Account name", "Posting date", "Document number", "Description"],
    },
    {
        "icon": "fa-scale-balanced", "label": "Trial Balance",
        "required": ["Account code", "Debit (period movement)", "Credit (period movement)"],
        "optional": ["Account name"],
    },
)

#: Results-page filter -> a queryset restriction.
_SHOW = {
    "issues": lambda qs: qs.exclude(status=RunLine.Status.MATCHED),
    "all": lambda qs: qs,
    "matched": lambda qs: qs.filter(status=RunLine.Status.MATCHED),
    "difference": lambda qs: qs.filter(status=RunLine.Status.DIFFERENCE),
    "left": lambda qs: qs.filter(status=RunLine.Status.ONLY_LEFT),
    "right": lambda qs: qs.filter(status=RunLine.Status.ONLY_RIGHT),
}


def _require_access(user):
    if not can_access(user):
        raise PermissionDenied("You do not have access to Revenue Reconciliation.")


def _visible_runs(user):
    """Everyone's runs for an admin; for anyone else, only the ones they prepared."""
    runs = ReconciliationRun.objects.all()
    return runs if is_admin(user) else runs.filter(created_by=user)


def _dashboard(request, form, status=200):
    runs = _visible_runs(request.user).select_related("created_by")[:RECENT_RUNS]
    return render(request, "revenue_reconciliation/dashboard.html", {
        "form": form,
        "runs": runs,
        "sees_everyone": is_admin(request.user),
        "column_guide": COLUMN_GUIDE,
        "limits": {"mb": parsing.MAX_BYTES // (1024 * 1024), "rows": parsing.MAX_ROWS},
    }, status=status)


@login_required
@require_GET
def dashboard(request):
    _require_access(request.user)
    return _dashboard(request, RunForm())


def _execute(data, user):
    """Read the three reports, compare them and store the result. Returns the run."""
    register = parsing.read_register(data["register_file"])
    ledger = parsing.read_general_ledger(data["gl_file"])
    balances = parsing.read_trial_balance(data["tb_file"])

    outcome = engine.reconcile(
        register.rows, ledger.rows, balances.rows,
        tolerance=data["tolerance"], period_from=data["period_from"], period_to=data["period_to"],
        account_prefix=data["account_prefix"],
    )
    outcome.summary["skipped_totals"] = {
        "register": register.skipped_totals, "gl": ledger.skipped_totals, "tb": balances.skipped_totals,
    }
    with transaction.atomic():
        run = ReconciliationRun.objects.create(
            title=data["title"], company=data["company"], currency=data["currency"],
            period_from=data["period_from"], period_to=data["period_to"],
            tolerance=data["tolerance"], account_prefix=data["account_prefix"],
            register_filename=os.path.basename(data["register_file"].name)[:255],
            gl_filename=os.path.basename(data["gl_file"].name)[:255],
            tb_filename=os.path.basename(data["tb_file"].name)[:255],
            summary=outcome.summary, created_by=user,
        )
        RunLine.objects.bulk_create([
            RunLine(run=run, section=line.section, key=line.key[:120], name=line.name[:255],
                    left_amount=line.left, right_amount=line.right, difference=line.difference,
                    status=line.status, detail=line.detail[:255])
            for line in outcome.lines
        ], batch_size=2000)
    return run


@login_required
@require_POST
def run_create(request):
    _require_access(request.user)
    form = RunForm(request.POST, request.FILES)
    if not form.is_valid():
        return _dashboard(request, form, status=400)
    try:
        run = _execute(form.cleaned_data, request.user)
    except parsing.SourceError as exc:
        form.add_error(None, str(exc))
        return _dashboard(request, form, status=400)
    except Exception:  # noqa: BLE001 - never show the raw error to the person
        logger.exception("Revenue reconciliation failed")
        form.add_error(None, "The reports could not be reconciled. Check that they are the right "
                             "files and not damaged, then try again.")
        return _dashboard(request, form, status=400)
    messages.success(request, "Reconciliation complete.")
    return redirect("revenue_reconciliation:run_detail", pk=run.pk)


def _section_labels(section):
    if section == RunLine.Section.DOCUMENT:
        return {
            "title": "Documents", "subtitle": "Sales Register vs General Ledger, by document number",
            "key": "Document number", "name": "Customer / account",
            "left": "Sales Register", "right": "General Ledger",
            "only_left": "Only in Register", "only_right": "Only in General Ledger",
        }
    return {
        "title": "Accounts", "subtitle": "General Ledger vs Trial Balance, by account",
        "key": "Account", "name": "Account name",
        "left": "General Ledger", "right": "Trial Balance",
        "only_left": "Only in General Ledger", "only_right": "Only in Trial Balance",
    }


@login_required
@require_GET
def run_detail(request, pk):
    _require_access(request.user)
    run = get_object_or_404(_visible_runs(request.user).select_related("created_by"), pk=pk)

    section = (RunLine.Section.ACCOUNT if request.GET.get("section") == "accounts"
               else RunLine.Section.DOCUMENT)
    show = request.GET.get("show", "issues")
    if show not in _SHOW:
        show = "issues"
    query = (request.GET.get("q") or "").strip()[:100]

    lines = _SHOW[show](run.lines.filter(section=section))
    if query:
        lines = lines.filter(Q(key__icontains=query) | Q(name__icontains=query))
    page = Paginator(lines, PAGE_SIZE).get_page(request.GET.get("page"))

    kept = {"section": "accounts" if section == RunLine.Section.ACCOUNT else "documents", "show": show}
    if query:
        kept["q"] = query
    return render(request, "revenue_reconciliation/run_detail.html", {
        "run": run,
        "summary": run.summary or {},
        "section": kept["section"],
        "labels": _section_labels(section),
        "page": page,
        "show": show,
        "q": query,
        "pager_query": urlencode(kept),
        "can_delete": True,
    })


@login_required
@require_GET
def run_export(request, pk):
    _require_access(request.user)
    run = get_object_or_404(_visible_runs(request.user).select_related("created_by"), pk=pk)
    return FileResponse(export.build(run), as_attachment=True,
                        filename=f"revenue_reconciliation_{run.pk}.xlsx", content_type=export.XLSX)


@login_required
@require_POST
def run_delete(request, pk):
    _require_access(request.user)
    run = get_object_or_404(_visible_runs(request.user), pk=pk)
    run.delete()
    messages.success(request, "Reconciliation deleted.")
    return redirect("revenue_reconciliation:dashboard")


@login_required
@require_GET
def template_download(request, kind):
    _require_access(request.user)
    if kind not in parsing.SOURCES:
        raise Http404("Unknown template.")
    return FileResponse(export.template(kind), as_attachment=True,
                        filename=f"{kind}_template.xlsx", content_type=export.XLSX)
