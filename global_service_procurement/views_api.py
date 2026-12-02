"""
Global Service Procurement — JSON API
─────────────────────────────────────────────────────────────────────────────
DRF views behind the three screens. The pattern is grocery_stock's: the page
view renders a shell, and the page's script fills it from here, so the browser
and any future client read exactly the same endpoints.

THE ACCESS RULE, RESTATED HERE BECAUSE THIS IS WHERE IT IS ENFORCED
Every Domestic Purchase queryset in this file is built by ``_domestic_scope``,
which routes through roles.scope_domestic_queryset. A Coll. No. User's request
is narrowed to their own rows before any filter, search or sort is applied, so
there is no query string that widens it. The two dashboards, both uploads, the
Subsidiaries data and the User Master are additionally gated on
GspAdminPermission, which a Coll. No. User never passes.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from logistics_performance.middleware import set_current_username

from . import roles
from .columns import (
    CURRENCY_MASTER_COLUMNS,
    DOMESTIC_COLUMNS,
    DOMESTIC_DIMENSIONS,
    DOMESTIC_FILTERS,
    DOMESTIC_INPUT_COLUMNS,
    PANEL_LIMITS,
    SUBSIDIARIES_COLUMNS,
    SUBSIDIARIES_DIMENSIONS,
    SUBSIDIARIES_FILTERS,
    SUBSIDIARIES_INPUT_COLUMNS,
    USER_MASTER_COLUMNS,
    dimension_by_name,
    field_names,
    header_for_field,
)
from .models import (
    GspCategoryMaster,
    GspCurrencyMaster,
    GspDomesticPurchase,
    GspModule,
    GspSubsidiariesAttachment,
    GspSubsidiariesPurchase,
    GspUserMaster,
    GspVendorMaster,
)
from .serializers import (
    GspCategoryMasterSerializer,
    GspCurrencyMasterSerializer,
    GspDomesticPurchaseSerializer,
    GspSubsidiariesAttachmentSerializer,
    GspSubsidiariesPurchaseSerializer,
    GspUserMasterSerializer,
    GspVendorMasterSerializer,
    subsidiaries_currency_problem,
)
from .services import (
    analytics,
    category_master,
    coll_master,
    currency_master,
    exchange_rates,
    pick_lists,
    subsidiaries_pricing,
)
from .services.excel import UploadError
from .services.uploads import UploadSpec, preview_payload

PAGE_SIZES = (25, 50, 100, 200)
DOMESTIC_NOUN = "Domestic Purchase"
SUBSIDIARIES_NOUN = "Subsidiaries Purchase"
DEFAULT_PAGE_SIZE = 50

# ── Upload behaviour for the two registers ─────────────────────────────────
#
# No natural key and no required columns: every row in the sheet is imported.
#
# Both were tried the other way round. Keying Domestic on
# (PR No. + PO No. + Short Text) meant a sheet that legitimately repeats those
# three — a call-off against a rate contract, a monthly billing line — had its
# earlier rows rejected as "superseded", which lost real data. And nothing on
# these sheets is reliably filled in, so there is no column that can be made
# compulsory without refusing rows the business considers valid.
#
# What IS caught is a whole-row duplicate (``detect_duplicates``): a line
# identical in every column to one already stored or to an earlier line of the
# same file. That is the same sheet uploaded twice, and it is skipped with a
# "Duplicate" remark instead of doubling the dashboard totals.


def _add_domestic_category(name):
    GspCategoryMaster.objects.create(module=GspModule.DOMESTIC, name=name)


DOMESTIC_UPLOAD = UploadSpec(
    model=GspDomesticPurchase,
    columns=DOMESTIC_COLUMNS,
    key_fields=(),
    sheet_name=DOMESTIC_NOUN,
    # Coll. No. is the one exception to "nothing on these sheets is
    # compulsory", and it earns it: it is the row-level access key. A row
    # imported without one appears on no Coll. No. User's grid and in no
    # Coll. No. summary — it is not a lenient import, it is a lost record.
    required=("coll_no",),
    # And it has to be a code somebody actually holds. A typo — "HKPP" for
    # "HKP" — used to import silently and then show up nowhere, which is the
    # hardest kind of data problem to notice. Checked against the User Master
    # at upload time instead, where the file is still in front of the person
    # who can fix it.
    exists_in={"coll_no": (
        coll_master.numbers,
        "is not a Buyer in the User Master — add it there first, "
        "or correct the sheet")},
    # Category Head against its master, with spelling suggestions — see
    # services/category_master.py. The uploader picks the correction in the
    # preview; nothing is changed without their choice.
    suggest={"amended_head": (
        lambda: category_master.names(GspModule.DOMESTIC),
        "Category Head master",
        _add_domestic_category)},
    # Month, Total Order Value and the INR and saving columns, worked out
    # the way a save works them out — see services/subsidiaries_pricing.py.
    enrich=subsidiaries_pricing.enrich_domestic_upload,
    detect_duplicates=True,
    label=DOMESTIC_NOUN + " rows",
)

# The fields the Domestic sheet will not import without. views_pages hands
# this to the page so the upload tab's column reference marks them, and the
# badge cannot drift from what the validator actually enforces.
DOMESTIC_REQUIRED_FIELDS = list(DOMESTIC_UPLOAD.required)

SUBSIDIARIES_UPLOAD = UploadSpec(
    model=GspSubsidiariesPurchase,
    columns=SUBSIDIARIES_COLUMNS,
    key_fields=(),
    sheet_name=SUBSIDIARIES_NOUN,
    # A Currency has to be a Code from the Currency Master — it is what the
    # exchange rate is fetched for, so a code outside it would leave every
    # INR figure on the row blank.
    exists_in={"currency": (
        currency_master.codes,
        "is not in the Currency Master — add it there first, or correct "
        "the sheet")},
    # Exchange rates for the whole file in one batch, then the INR and
    # saving columns — see services/subsidiaries_pricing.py.
    enrich=subsidiaries_pricing.enrich_upload,
    detect_duplicates=True,
    label=SUBSIDIARIES_NOUN + " rows",
)

CURRENCY_MASTER_UPLOAD = UploadSpec(
    model=GspCurrencyMaster,
    columns=CURRENCY_MASTER_COLUMNS,
    # One row per Code: uploading the sheet again updates the Country and
    # Currency name rather than adding the code twice.
    key_fields=("code",),
    sheet_name="Currency Master",
    required=("country", "currency", "code"),
    # Only a real currency code is stored — one the rates service can
    # convert (or, while it cannot be reached, an ISO 4217 code). Anything
    # else is listed in the preview and not inserted.
    exists_in={"code": (
        currency_master.recognised,
        "is not a recognised currency code — use the three-letter ISO code, "
        "e.g. USD")},
    enrich=currency_master.enrich_upload,
    label="currencies",
)

USER_MASTER_UPLOAD = UploadSpec(
    model=GspUserMaster,
    columns=USER_MASTER_COLUMNS,
    # The User Master keeps its key — the specification is explicit that a
    # "Duplicate Collective Number should update the existing row (upsert on
    # Collective Number)", and unlike the registers this table is a mapping
    # where one code must mean one person.
    key_fields=("collective_number",),
    sheet_name="User Master",
    # Collective Number alone, and only because the column is UNIQUE in the
    # schema and is the key everything else joins on — two blank ones cannot
    # both be stored. Name and E-mail ID are no longer compulsory: a mapping
    # row with a code and nothing else is still a row worth keeping.
    required=("collective_number",),
    label="users",
)

DOMESTIC_SEARCH_FIELDS = ("client", "pr_no", "po_no", "vendor", "short_text",
                          "coll_no", "head", "product_service", "nego_by")
SUBSIDIARIES_SEARCH_FIELDS = ("country", "product_name", "po_no", "vendor",
                              "short_text")


# ═══════════════════════════════════════════════════════════════════════════
# Shared query helpers
# ═══════════════════════════════════════════════════════════════════════════

def _filter_values(params, name):
    """
    Every value chosen for one filter: de-duplicated, blanks dropped.

    The filter bar is a multi-select, so it sends its selection as a repeated
    parameter — ``?head=Marketing&head=IT``. A single ``?head=Marketing``,
    from a bookmark or a hand-typed URL, is simply a selection of one and
    still works, which is what keeps every link anyone saved before the bar
    grew checkboxes pointing at the same rows.
    """
    if hasattr(params, "getlist"):
        raw = params.getlist(name)
    else:                                   # a plain dict, in tests
        raw = [params.get(name)]

    seen, out = set(), []
    for value in raw:
        value = (value or "").strip()
        # Case-insensitively unique, because that is how they are matched
        # below: "Marketing" and "marketing" would otherwise be two clauses
        # selecting exactly the same rows.
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _apply_filters(queryset, params, filters):
    """
    Exact-match filters from the dashboard's filter bar.

    Values *within* one filter are OR-ed and filters are AND-ed together, so
    Head in (Marketing, IT) AND Vendor in (Acme) reads the way the checkboxes
    look: widening one dimension, narrowing across dimensions.

    ``iexact`` throughout: every one of these columns is hand-typed, and a
    user ticking "Marketing" means the rows spelled "marketing" as well.
    There is no ``__iin``, so the OR is spelled out — the lists come from the
    distinct-values endpoint, which is capped, so this cannot run away.
    """
    for spec in filters:
        values = _filter_values(params, spec["name"])
        if not values:
            continue
        # A spec with a ``blank_label`` offers its empty rows under that
        # name ("Not released"); choosing it selects the blanks.
        blank = (spec.get("blank_label") or "").casefold()
        clause = Q()
        for value in values:
            if blank and value.casefold() == blank:
                clause |= Q(**{spec["field"]: ""})
            else:
                clause |= Q(**{"{}__iexact".format(spec["field"]): value})
        queryset = queryset.filter(clause)
    return queryset


def _apply_search(queryset, params, search_fields):
    term = (params.get("search") or "").strip()
    if not term:
        return queryset
    clause = Q()
    for field in search_fields:
        clause |= Q(**{"{}__icontains".format(field): term})
    return queryset.filter(clause)


def _apply_ordering(queryset, params, columns):
    """Sort by any column on the sheet; anything else falls back to the model's
    own ordering rather than erroring on a hand-edited query string."""
    raw = (params.get("ordering") or "").strip()
    if not raw:
        return queryset
    field = raw[1:] if raw.startswith("-") else raw
    if field not in set(field_names(columns)) | {"id"}:
        return queryset
    return queryset.order_by(raw, "-id")


def _paginate(queryset, params):
    try:
        page = max(1, int(params.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int(params.get("page_size", DEFAULT_PAGE_SIZE))
    except (TypeError, ValueError):
        page_size = DEFAULT_PAGE_SIZE
    if page_size not in PAGE_SIZES:
        page_size = DEFAULT_PAGE_SIZE

    count = queryset.count()
    start = (page - 1) * page_size
    return queryset[start:start + page_size], {
        "count": count, "page": page, "page_size": page_size,
    }


def _rejected_fields(updates, allowed, headers):
    """The headers of every field in ``updates`` the caller may not write."""
    rejected = set()
    for change in updates:
        rejected.update(headers.get(field, field) for field in change
                        if field != "id" and field not in allowed)
    return rejected


def _typed(model, instance, field, value):
    """
    ``value`` as the model field would store it. Raises ValidationError.

    to_python turns "2026-04-01" into a date and "215000" into a Decimal, so
    the comparison against the stored value is like with like. Without it
    every numeric cell would look changed and be rewritten on every save.
    """
    typed = model._meta.get_field(field).to_python(
        value.strip() if isinstance(value, str) else value)
    # A cleared cell is "" on a CharField and None on the rest — the same
    # convention models.text() sets.
    if typed is None and isinstance(getattr(instance, field), str):
        typed = ""
    return typed


def _plan_row(model, instance, change, headers, invalid, field_errors):
    """``{field: typed value}`` for what ``change`` actually alters on
    ``instance``. Fields that fail to parse go to ``invalid`` instead."""
    dirty = {}
    for field, value in change.items():
        if field == "id":
            continue
        try:
            typed = _typed(model, instance, field, value)
        except ValidationError as exc:
            message = "; ".join(exc.messages)
            invalid.append("row {} · {}: {}".format(
                change.get("id"), headers.get(field, field), message))
            # Keyed by field as well, so an edit modal can put the message
            # against the input that caused it instead of in a banner.
            field_errors.setdefault(field, message)
            continue
        if getattr(instance, field) != typed:
            dirty[field] = typed
    return dirty


def _plan_updates(scope, model, updates, headers):
    """
    Pass 1 — resolve and type-check everything, writing nothing.

    Returns ``(planned, missing, invalid, field_errors)``. A grid Submit is
    one action to the person pressing it, so it either applies or it does
    not; validating halfway through and stopping would leave the screen
    disagreeing with the database about the rows before the bad one.
    """
    planned, missing, invalid, field_errors = [], [], [], {}
    for change in updates:
        row_id = change.get("id")
        instance = scope.filter(pk=row_id).first()
        if instance is None:
            # Either the row does not exist or it is not theirs. Both are
            # answered the same way on purpose: distinguishing them would
            # confirm the existence of rows outside the caller's scope, which
            # is precisely what the scope exists to hide.
            missing.append(row_id)
            continue
        dirty = _plan_row(model, instance, change, headers, invalid, field_errors)
        if dirty:
            planned.append((instance, dirty))
    return planned, missing, invalid, field_errors


def _saved_payload(updates, saved, missing):
    """The success response's body, worded for one row or a batch."""
    payload = {"success": True, "saved": saved,
               "unchanged": len(updates) - saved - len(missing)}
    if missing:
        payload["message"] = (
            "{} of {} row(s) saved. The rest are outside the records "
            "assigned to you.".format(saved, len(updates)))
    elif len(updates) == 1:
        payload["message"] = ("Record saved." if saved
                              else "Nothing changed — the values are as "
                                   "they were.")
    return payload


def _save_rows(request, scope, model, columns, allowed):
    """
    Apply a batch of row edits. Shared by both registers' save endpoints.

    Body: ``{"updates": [{"id": 12, "vendor": "Acme"}, ...]}`` — one entry per
    row, carrying only the fields that changed. The edit modal sends a single
    entry; the Coll. No. User's grid sends one per row they touched. Both go
    through here, so a rule can only be enforced in one place.

    ``scope`` is the queryset a row must be found in, and ``allowed`` the
    field names that may be written. Neither is inferred from the request:
    the caller states them, having already applied its own permission class.
    """
    updates = request.data.get("updates")
    if not isinstance(updates, list) or not updates:
        return Response({"success": False, "message": "Nothing to save."},
                        status=status.HTTP_400_BAD_REQUEST)

    headers = header_for_field(columns)

    # The field allow-list rejects outright rather than quietly dropping the
    # field: a silent drop would tell the user their edit saved when it did
    # not.
    rejected = _rejected_fields(updates, allowed, headers)
    if rejected:
        return Response(
            {"success": False,
             "message": "You may not edit: {}. Only {} is editable for "
                        "your role.".format(
                            ", ".join(sorted(rejected)),
                            ", ".join(sorted(headers.get(f, f) for f in allowed)))},
            status=status.HTTP_403_FORBIDDEN)

    planned, missing, invalid, field_errors = _plan_updates(
        scope, model, updates, headers)

    if invalid:
        return Response(
            {"success": False,
             "errors": field_errors,
             "message": "Nothing was saved — " + " · ".join(invalid)},
            status=status.HTTP_400_BAD_REQUEST)

    # A single row that could not be found is the edit modal's case: the row
    # was removed, or was never the caller's. Saying so beats reporting
    # "0 of 1 saved" against a form the user is still looking at.
    if len(updates) == 1 and missing:
        return Response(
            {"success": False,
             "message": "That record is no longer available to you — it may "
                        "have been removed. Refresh and try again."},
            status=status.HTTP_404_NOT_FOUND)

    # Pass 2 — apply. One transaction, and instance.save() rather than a
    # bulk_update so CurrentUserMiddleware stamps updated_by on each row.
    _stamp_user(request)
    with transaction.atomic():
        for instance, dirty in planned:
            for field, typed in dirty.items():
                setattr(instance, field, typed)
            instance.save()

    return Response(_saved_payload(updates, len(planned), missing))


def _create_row(request, columns, serializer_class, noun):
    """
    Create one row from the Add Record modal. Shared by both registers.

    Body: ``{"row": {"vendor": "Acme", "po_no": "PO-1", ...}}`` — the modal
    sends only the fields the user actually filled in.

    Blanks are dropped rather than written, so a new row lands with the same
    shape an uploaded one does: "" on a text column, NULL on a rate or an
    amount. That is also why nothing here is compulsory — neither sheet has a
    column that is reliably filled in (see the UploadSpec notes above), and a
    form that insisted on one would refuse rows the business considers valid.
    An entirely empty row is still refused: that is a misclick, not a record.
    """
    payload = request.data.get("row")
    if not isinstance(payload, dict):
        return Response({"success": False, "message": "Nothing to add."},
                        status=status.HTTP_400_BAD_REQUEST)

    allowed = set(field_names(columns))
    headers = header_for_field(columns)

    # Same reasoning as _save_rows: an unknown field is rejected rather than
    # quietly dropped, so nobody is told their entry saved when it did not.
    rejected = sorted(set(payload) - allowed - {"id"})
    if rejected:
        return Response(
            {"success": False,
             "message": "Not a {} column: {}.".format(
                 noun, ", ".join(headers.get(f, f) for f in rejected))},
            status=status.HTTP_400_BAD_REQUEST)

    data = {}
    for field in allowed:
        if field not in payload:
            continue
        value = payload[field]
        if isinstance(value, str):
            value = value.strip()
        if value in ("", None):
            continue
        data[field] = value

    if not data:
        return Response(
            {"success": False,
             "message": "Fill in at least one field before adding a record."},
            status=status.HTTP_400_BAD_REQUEST)

    serializer = serializer_class(data=data)
    if not serializer.is_valid():
        first = next(iter(serializer.errors.items()))
        message = first[1][0] if isinstance(first[1], list) else first[1]
        return Response(
            {"success": False,
             "errors": serializer.errors,
             "message": "Nothing was added — {}: {}".format(
                 headers.get(first[0], first[0]), message)},
            status=status.HTTP_400_BAD_REQUEST)

    # Stamped before save so CurrentUserMiddleware writes created_by, exactly
    # as it does for an imported row.
    _stamp_user(request)
    instance = serializer.save()
    return Response({"success": True, "id": instance.pk,
                     "message": "{} record added.".format(noun)},
                    status=status.HTTP_201_CREATED)


def _bulk_delete(request, scope, filters, search_fields, noun):
    """
    Soft-delete many rows at once. Shared by both registers.

    Two shapes, because there are two jobs:

        {"ids": [12, 13, 14]}     the rows ticked on the page
        {"all_matching": true}    everything the current filter leaves in
                                  scope, however many pages that is

    The second reads its filters from the *query string*, not the body — the
    caller posts to the same URL with the same query string the grid is
    showing, so "delete all matching" cannot mean anything other than what the
    user is looking at. Sending them separately would allow the two to drift.

    ``all_matching`` has to be sent explicitly and cannot be inferred from an
    absent id list: "delete the rows I selected" with an empty selection must
    mean nothing at all, never "delete the register".

    SOFT, AND IN ONE STATEMENT
    The rows are marked deleted rather than removed — the same soft delete the
    rest of NexGen uses, so a mistaken purge is recoverable by whoever
    administers the database and an audit still shows what was there.

    It is one UPDATE rather than a loop of save() calls. The loop is what
    logistics_performance does and it is fine for a page of rows; this
    endpoint is expected to be pointed at five thousand, where a round trip
    per row is the difference between an action and an outage. The columns
    ``soft_delete`` would have written are written here by name, including
    updated_at — which ``update()`` does not maintain for us, auto_now being a
    save()-time behaviour.
    """
    body = request.data if hasattr(request.data, "get") else {}
    ids = body.get("ids")
    everything = body.get("all_matching") is True

    if everything:
        queryset = _apply_filters(scope, request.query_params, filters)
        queryset = _apply_search(queryset, request.query_params, search_fields)
    else:
        if not isinstance(ids, list) or not ids:
            return Response(
                {"success": False,
                 "message": "Select the records you want to delete first."},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            ids = [int(one) for one in ids]
        except (TypeError, ValueError):
            return Response({"success": False, "message": "Invalid selection."},
                            status=status.HTTP_400_BAD_REQUEST)
        # Filtered through the caller's scope, not looked up globally: an id
        # outside it is simply not found, exactly as it is on save.
        queryset = scope.filter(pk__in=ids)

    deleted = queryset.update(
        is_deleted=True,
        deleted_by=request.user.get_username(),
        deleted_at=timezone.now(),
        updated_at=timezone.now(),
        updated_by=request.user.get_username(),
    )

    if not deleted:
        return Response(
            {"success": False,
             "message": "Nothing was deleted — those records are no longer "
                        "available to you."},
            status=status.HTTP_404_NOT_FOUND)

    return Response({
        "success": True,
        "deleted": deleted,
        "message": "{} {} record{} deleted.".format(
            deleted, noun, "" if deleted == 1 else "s"),
    })


PANEL_ORDER_NAMES = {"value", "saving", "rows", "name", "chrono"}


def _panel_view(request, queryset, dimensions, filters, labels=None,
                measures=None):
    """
    One dashboard panel's data — the endpoint behind the per-panel charts.

    Query string: ``?dimension=vendor&order=saving&limit=10`` plus any of the
    page's own filters. A panel that follows the page filter and a panel that
    carries its own send the same request with a different filter set; there
    is no "whose filter is this" flag, because the caller has already decided
    and the server has no use for the answer.

    THE DIMENSION IS RESOLVED, NEVER INTERPOLATED
    ``dimension`` names a spec in columns.DOMESTIC_DIMENSIONS or its
    Subsidiaries twin and is looked up there. An unknown name is refused
    rather than passed to ``values()`` — that list is a closed set precisely
    so a query string cannot choose the column a queryset groups by.

    ``limit`` is likewise checked against PANEL_LIMITS rather than trusted: a
    hand-typed ``?limit=100000`` on a Vendor column is a way to ask the
    browser to draw a hundred thousand bars.
    """
    params = request.query_params
    specs = dimension_by_name(dimensions)

    name = (params.get("dimension") or "").strip()
    dimension = specs.get(name)
    if dimension is None:
        return Response(
            {"success": False,
             "message": 'Not something this dashboard can group by: "{}".'
                        .format(name or "(nothing)"),
             "available": [d["name"] for d in dimensions]},
            status=status.HTTP_400_BAD_REQUEST)

    order = (params.get("order") or "").strip() or dimension.get("order")
    if order not in PANEL_ORDER_NAMES:
        order = dimension.get("order") or "value"

    raw_limit = (params.get("limit") or "").strip()
    limit = None
    if raw_limit and raw_limit.lower() not in ("all", "none", "0"):
        try:
            candidate = int(raw_limit)
        except (TypeError, ValueError):
            candidate = None
        # Only the offered caps, so the control and the endpoint cannot
        # disagree about what "Top 10" means.
        limit = candidate if candidate in PANEL_LIMITS else None

    queryset = _apply_filters(queryset, params, filters)
    payload = analytics.panel(queryset, dimension, order=order, limit=limit,
                              labels=labels, measures=measures)
    payload["success"] = True
    payload["as_of"] = timezone.localdate().isoformat()
    return Response(payload)


def _stamp_user(request):
    """
    Re-stamp the audit thread-local after DRF has authenticated.

    CurrentUserMiddleware reads request.user before the view runs, which is
    still anonymous for a token-authenticated request — see the same note in
    grocery_stock.views.MasterViewSet.initial.
    """
    if request.user and request.user.is_authenticated:
        set_current_username(request.user.get_username())


def _upload_view(request, spec):
    """POST .../upload/ — parse, classify, store the preview, write nothing."""
    file_obj = request.FILES.get("file")
    if not file_obj:
        return Response({"success": False, "message": "No file uploaded."},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        preview, summary = spec.parse(file_obj, file_obj.name)
    except UploadError as exc:
        return Response({"success": False, "message": str(exc)},
                        status=status.HTTP_400_BAD_REQUEST)

    token = spec.store(request, preview, summary, file_obj.name)
    return Response(preview_payload(preview, summary, token))


def _confirm_view(request, spec):
    """POST .../upload/confirm/ — import what the preview accepted."""
    token = request.data.get("token") if hasattr(request.data, "get") else None
    stored = spec.load(request, token)
    if stored is None:
        return Response(
            {"success": False,
             "message": "The preview has expired — upload the file again."},
            status=status.HTTP_400_BAD_REQUEST)

    _stamp_user(request)
    # The uploader's answers to the preview's corrections panel —
    # {field: {typed value: {"action": "replace"|"add"|"skip", "value": …}}}.
    corrections = request.data.get("corrections") if hasattr(request.data, "get") else None
    if not isinstance(corrections, dict):
        corrections = {}
    result = spec.commit(stored, corrections=corrections, request=request,
                         token=token)
    spec.discard(request)
    result["success"] = True
    return Response(result)


def _cancel_view(request, spec):
    spec.discard(request)
    return Response({"success": True})


# ═══════════════════════════════════════════════════════════════════════════
# 1. USER MASTER
# ═══════════════════════════════════════════════════════════════════════════

class GspUserMasterViewSet(viewsets.ModelViewSet):
    """
    CRUD plus bulk upload for the user ↔ Collective Number mapping.

    Administrators only: this table is what decides who sees which Domestic
    Purchase rows, so a Coll. No. User being able to edit it would let them
    reassign themselves.
    """
    queryset = GspUserMaster.objects.all()
    serializer_class = GspUserMasterSerializer
    permission_classes = [roles.GspAdminPermission]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        _stamp_user(request)

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params

        term = (params.get("search") or "").strip()
        if term:
            queryset = queryset.filter(
                Q(name__icontains=term)
                | Q(collective_number__icontains=term)
                | Q(email_id__icontains=term))

        role = (params.get("role") or "").strip()
        if role in ("admin", "user"):
            queryset = queryset.filter(role=role)
        return queryset

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        page, meta = _paginate(queryset, request.query_params)
        meta.update({
            "results": self.get_serializer(page, many=True).data,
            "admins": self.get_queryset().filter(role="admin").count(),
        })
        return Response(meta)

    def perform_destroy(self, instance):
        """Soft delete — the row stops granting access immediately but stays
        available to anyone auditing who could see what, and when."""
        instance.soft_delete(self.request.user.get_username())

    @action(detail=False, methods=["post"], url_path="upload")
    def upload(self, request):
        return _upload_view(request, USER_MASTER_UPLOAD)

    @action(detail=False, methods=["post"], url_path="upload/confirm")
    def upload_confirm(self, request):
        return _confirm_view(request, USER_MASTER_UPLOAD)

    @action(detail=False, methods=["post"], url_path="upload/cancel")
    def upload_cancel(self, request):
        return _cancel_view(request, USER_MASTER_UPLOAD)


class GspCurrencyMasterViewSet(viewsets.ModelViewSet):
    """
    CRUD plus bulk upload for the Currency Master — Country, Currency, Code.

    Administrators only, like every master in this module. ``?all=1`` returns
    the whole list unpaginated, as dropdown options for the Subsidiaries
    register's Currency.
    """
    queryset = GspCurrencyMaster.objects.all()
    serializer_class = GspCurrencyMasterSerializer
    permission_classes = [roles.GspAdminPermission]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        _stamp_user(request)

    def get_queryset(self):
        queryset = super().get_queryset()
        term = (self.request.query_params.get("search") or "").strip()
        if term:
            queryset = queryset.filter(
                Q(country__icontains=term)
                | Q(currency__icontains=term)
                | Q(code__icontains=term))
        return queryset

    def list(self, request, *args, **kwargs):
        if request.query_params.get("all"):
            return Response({"results": currency_master.options()})
        queryset = self.get_queryset()
        page, meta = _paginate(queryset, request.query_params)
        meta["results"] = self.get_serializer(page, many=True).data
        meta["total"] = GspCurrencyMaster.objects.count()
        return Response(meta)

    def perform_destroy(self, instance):
        instance.soft_delete(self.request.user.get_username())

    @action(detail=False, methods=["post"], url_path="upload")
    def upload(self, request):
        return _upload_view(request, CURRENCY_MASTER_UPLOAD)

    @action(detail=False, methods=["post"], url_path="upload/confirm")
    def upload_confirm(self, request):
        return _confirm_view(request, CURRENCY_MASTER_UPLOAD)

    @action(detail=False, methods=["post"], url_path="upload/cancel")
    def upload_cancel(self, request):
        return _cancel_view(request, CURRENCY_MASTER_UPLOAD)


# ═══════════════════════════════════════════════════════════════════════════
# 2. DOMESTIC PURCHASE
# ═══════════════════════════════════════════════════════════════════════════

def _domestic_scope(request):
    """
    THE row-level control. Every Domestic endpoint starts here.

    Admin gets the whole register; everyone else gets only the rows whose
    Coll. No. is theirs, and a signed-in user with no User Master row gets
    none. Nothing downstream can widen this.
    """
    return roles.scope_domestic_queryset(
        GspDomesticPurchase.objects.all(), request.user)


class DomesticRowsView(APIView):
    """GET the register, scoped, filtered, searched, sorted and paginated."""
    permission_classes = [roles.GspModulePermission]

    def get(self, request):
        params = request.query_params
        queryset = _domestic_scope(request)
        queryset = _apply_filters(queryset, params, DOMESTIC_FILTERS)
        queryset = _apply_search(queryset, params, DOMESTIC_SEARCH_FIELDS)
        queryset = _apply_ordering(queryset, params, DOMESTIC_COLUMNS)

        page, meta = _paginate(queryset, params)
        meta["results"] = GspDomesticPurchaseSerializer(page, many=True).data
        # The grid's own footer totals, over the whole filtered set rather
        # than the visible page — a per-page total would be meaningless.
        meta["totals"] = analytics.cards(queryset)
        meta["editable_fields"] = sorted(
            roles.editable_fields(request.user)
            or field_names(DOMESTIC_INPUT_COLUMNS))
        meta["is_admin"] = roles.is_admin(request.user)
        return Response(meta)


class DomesticSaveView(APIView):
    """
    POST a row edit from the register — the edit modal's Save, or the Coll.
    No. User's Submit.

    Body: ``{"updates": [{"id": 12, "coll_no": "HKP"}, ...]}``.

    A Coll. No. User may send only ``coll_no``, and only for rows already in
    their scope. Both halves are checked in _save_rows: the field allow-list
    rejects anything else, and the row lookup runs against the scoped
    queryset, so an id belonging to someone else is simply not found.
    """
    permission_classes = [roles.GspModulePermission]

    def post(self, request):
        allowed = roles.editable_fields(request.user)
        if allowed is None:
            # Every typed column. The INR and saving columns are worked out
            # on save, never written.
            allowed = set(field_names(DOMESTIC_INPUT_COLUMNS))
        return _save_rows(request, _domestic_scope(request),
                          GspDomesticPurchase, DOMESTIC_COLUMNS, allowed)


class DomesticCreateView(APIView):
    """
    POST a new Domestic Purchase row — the Add Record modal.

    Administrators only. A Coll. No. User may reassign the Coll. No. on rows
    that are already theirs; inventing a row is not the same permission, and
    a row they created with someone else's Coll. No. would leave their own
    scope the moment it was saved.
    """
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _create_row(request, DOMESTIC_INPUT_COLUMNS,
                           GspDomesticPurchaseSerializer, DOMESTIC_NOUN)


class DomesticBulkDeleteView(APIView):
    """
    POST to remove Domestic Purchase rows — the grid's tick-and-delete.

    Administrators only. A Coll. No. User may reassign the Coll. No. on rows
    that are already theirs; removing a record is a different permission
    entirely, and one they have no reason to hold — the register is the
    company's, not their worklist.
    """
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        _stamp_user(request)
        return _bulk_delete(request, _domestic_scope(request),
                            DOMESTIC_FILTERS, DOMESTIC_SEARCH_FIELDS,
                            DOMESTIC_NOUN)


class DomesticDashboardView(APIView):
    """
    Cards and charts. Administrators only.

    This is the endpoint behind the rule that a Coll. No. User "cannot see
    dashboard, cards, or charts": hiding the page is not enough if its data is
    a URL away, so the permission class refuses them here too.
    """
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        queryset = _apply_filters(_domestic_scope(request),
                                  request.query_params, DOMESTIC_FILTERS)
        # The Coll. No. summary names the person beside the code — one extra
        # query for the whole dashboard, and the alternative is a table of
        # two-letter codes nobody can read without the User Master open in
        # another tab.
        payload = analytics.domestic_dashboard(
            queryset, coll_names=coll_master.name_map())
        payload["as_of"] = timezone.localdate().isoformat()
        return Response(payload)


class DomesticCardsView(APIView):
    """
    GET just the three header cards, for the page's own filter.

    Its own endpoint rather than a corner of the dashboard payload: the cards
    are the one thing the dashboard shows before any filter is applied, so
    fetching them must not also compute five breakdowns that are not going to
    be drawn.
    """
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        queryset = _apply_filters(_domestic_scope(request),
                                  request.query_params, DOMESTIC_FILTERS)
        return Response({"success": True,
                         "cards": analytics.cards(queryset),
                         "as_of": timezone.localdate().isoformat()})


class DomesticPanelView(APIView):
    """One Domestic dashboard panel. Administrators only, like the dashboard
    it belongs to — hiding the page is not enough if its data is a URL away."""
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        return _panel_view(request, _domestic_scope(request),
                           DOMESTIC_DIMENSIONS, DOMESTIC_FILTERS,
                           labels=coll_master.name_map())


class DomesticFiltersView(APIView):
    """
    Distinct values for the filter bar, over the caller's own scope.

    Coll. No. comes back labelled with the name from the User Master — see
    analytics.filter_options. The values themselves are untouched codes, so
    the query the browser sends back is the query it always sent.
    """
    permission_classes = [roles.GspModulePermission]

    def get(self, request):
        return Response(analytics.filter_options(
            _domestic_scope(request), DOMESTIC_FILTERS,
            label_maps={"coll_no": coll_master.name_map()}))


class CollMasterOptionsView(APIView):
    """
    GET the whole Coll. No. master as dropdown options — the list behind the
    editable Coll. No. cell on the Domestic register.

    Open to both roles, not administrators only. A Coll. No. User's one
    permitted edit *is* reassigning this column, and they cannot pick a
    colleague's code from a list they are not allowed to read. Nothing here is
    a secret they do not already have: their own grid shows Coll. Nos, and
    every value in it is a colleague's initials.

    The whole master rather than the codes present in the register, because
    the point of the control is to hand a row to someone — including someone
    who has no rows yet.
    """
    permission_classes = [roles.GspModulePermission]

    def get(self, request):
        options = coll_master.options()
        return Response({"results": options, "count": len(options)})


def _pick_list(request, module, queryset):
    field = (request.query_params.get("field") or "").strip()
    if field not in pick_lists.FIELDS[module]:
        return Response({"success": False, "message": "No such list."},
                        status=status.HTTP_400_BAD_REQUEST)
    options = pick_lists.options(module, field, queryset)
    return Response({"results": options, "count": len(options)})


class DomesticOptionsView(APIView):
    """
    GET ?field=uom|vendor — the searchable UoM and Vendor dropdowns on the
    Add/Edit card. Open to both roles, since a Buyer edits through that card
    too; the register's own values come from their scope alone.
    """
    permission_classes = [roles.GspModulePermission]

    def get(self, request):
        return _pick_list(request, GspModule.DOMESTIC, _domestic_scope(request))


class DomesticUploadView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _upload_view(request, DOMESTIC_UPLOAD)


class DomesticUploadConfirmView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _confirm_view(request, DOMESTIC_UPLOAD)


class DomesticUploadCancelView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _cancel_view(request, DOMESTIC_UPLOAD)


# ═══════════════════════════════════════════════════════════════════════════
# 3. SUBSIDIARIES PURCHASE — administrators only, throughout
# ═══════════════════════════════════════════════════════════════════════════

class SubsidiariesRowsView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        params = request.query_params
        queryset = GspSubsidiariesPurchase.objects.all()
        queryset = _apply_filters(queryset, params, SUBSIDIARIES_FILTERS)
        queryset = _apply_search(queryset, params, SUBSIDIARIES_SEARCH_FIELDS)
        queryset = _apply_ordering(queryset, params, SUBSIDIARIES_COLUMNS)
        # One query for the page's attachments, active ones only — the
        # explicit queryset is what keeps a removed file off the list.
        queryset = queryset.prefetch_related(Prefetch(
            "attachments", queryset=GspSubsidiariesAttachment.objects.all()))

        page, meta = _paginate(queryset, params)
        meta["results"] = GspSubsidiariesPurchaseSerializer(page, many=True).data
        meta["totals"] = analytics.cards(queryset)
        meta["is_admin"] = True
        return Response(meta)


class SubsidiariesSaveView(APIView):
    """
    POST a row edit from the Subsidiaries register.

    Administrators only, and every column is writable: unlike Domestic there
    is no per-user ownership on this sheet, so there is no narrower scope to
    apply and no field to withhold. Corrections used to mean re-uploading the
    row; the edit modal makes a one-cell typo a one-field fix.
    """
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        # The Currency must be in the Currency Master, checked before
        # anything is written — the same rule the Add card and the upload
        # apply.
        updates = request.data.get("updates")
        if isinstance(updates, list):
            for change in updates:
                if isinstance(change, dict) and "currency" in change:
                    problem = subsidiaries_currency_problem(change["currency"])
                    if problem:
                        return Response(
                            {"success": False,
                             "errors": {"currency": problem},
                             "message": "Nothing was saved — Currency: " + problem},
                            status=status.HTTP_400_BAD_REQUEST)
        # The derived INR and saving columns are not in the allow-list: they
        # are worked out on save, never written.
        return _save_rows(request, GspSubsidiariesPurchase.objects.all(),
                          GspSubsidiariesPurchase, SUBSIDIARIES_COLUMNS,
                          set(field_names(SUBSIDIARIES_INPUT_COLUMNS)))


class SubsidiariesCreateView(APIView):
    """POST a new Subsidiaries Purchase row — the Add Record modal."""
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _create_row(request, SUBSIDIARIES_INPUT_COLUMNS,
                           GspSubsidiariesPurchaseSerializer,
                           SUBSIDIARIES_NOUN)


class ExchangeRateView(APIView):
    """
    GET ?currency=EUR&date=2026-04-12 — the rate the Add/Edit card fills in
    while the user is still typing, so they see the INR figures before
    saving. The save looks the rate up again itself; this is a preview of
    it, not an input to it.
    """
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        code = exchange_rates.normalise_code(request.query_params.get("currency"))
        day = exchange_rates.as_date(request.query_params.get("date"))
        if not code or day is None:
            return Response(
                {"success": False,
                 "message": "Choose a Currency and a PO Date first."},
                status=status.HTTP_400_BAD_REQUEST)
        rate = exchange_rates.rate_for(code, day)
        if rate is None:
            return Response(
                {"success": False, "currency": code, "date": day.isoformat(),
                 "message": "No exchange rate is available for {} on {} — "
                            "enter it by hand.".format(
                                code, day.strftime("%d-%m-%Y"))},
                status=status.HTTP_404_NOT_FOUND)
        return Response({
            "success": True, "currency": code, "date": day.isoformat(),
            "rate": str(subsidiaries_pricing.stored_rate(rate)),
        })


# ── Subsidiaries attachments ────────────────────────────────────────────────
#
# The Add/Edit modal saves the row as JSON first, then posts its files here
# against the row's id — the same split the PR Tracker's Assign screen makes
# between the form and its documents, and the same limits.

ATTACHMENT_EXTENSIONS = frozenset({
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ppt", ".pptx",
    ".txt", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".msg", ".eml",
})
ATTACHMENT_MAX_BYTES = 15 * 1024 * 1024     # per file
ATTACHMENT_MAX_COUNT = 10                   # per record


class SubsidiariesAttachmentUploadView(APIView):
    """
    POST multipart ``files`` (repeated) to attach documents to one row.

    A bad file among several is refused on its own and named in ``problems``;
    the good ones are kept. The cap is per record, counting what is already
    attached.
    """
    permission_classes = [roles.GspAdminPermission]

    def post(self, request, pk):
        purchase = GspSubsidiariesPurchase.objects.filter(pk=pk).first()
        if purchase is None:
            return Response({"success": False,
                             "message": "That record is no longer available."},
                            status=status.HTTP_404_NOT_FOUND)

        files = [f for f in request.FILES.getlist("files") if f]
        room = ATTACHMENT_MAX_COUNT - purchase.attachments.count()
        problems = []
        if len(files) > max(room, 0):
            problems.append(
                "A record holds at most {} attachments — {} file(s) were not "
                "saved.".format(ATTACHMENT_MAX_COUNT, len(files) - max(room, 0)))
            files = files[:max(room, 0)]

        _stamp_user(request)
        saved = []
        for upload in files:
            name = (upload.name or "document").strip()
            ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
            if ext not in ATTACHMENT_EXTENSIONS:
                problems.append("“{}” was not saved — {} files are not "
                                "accepted.".format(name, ext or "those"))
                continue
            if upload.size > ATTACHMENT_MAX_BYTES:
                problems.append("“{}” was not saved — it is larger than "
                                "{} MB.".format(name, ATTACHMENT_MAX_BYTES // (1024 * 1024)))
                continue
            saved.append(GspSubsidiariesAttachment.objects.create(
                purchase=purchase,
                file=upload,
                original_name=name[:255],
                size_bytes=upload.size or 0,
                content_type=(getattr(upload, "content_type", "") or "")[:120],
            ))

        return Response({
            "success": True,
            "saved": len(saved),
            "problems": problems,
            "attachments": GspSubsidiariesAttachmentSerializer(
                purchase.attachments.all(), many=True).data,
        })


class SubsidiariesAttachmentDeleteView(APIView):
    """POST to remove one attachment — a soft delete, like every row here."""
    permission_classes = [roles.GspAdminPermission]

    def post(self, request, pk):
        attachment = GspSubsidiariesAttachment.objects.filter(pk=pk).first()
        if attachment is None:
            return Response({"success": False,
                             "message": "That attachment is already gone."},
                            status=status.HTTP_404_NOT_FOUND)
        attachment.soft_delete(request.user.get_username())
        return Response({"success": True, "message": "Attachment removed."})


class SubsidiariesBulkDeleteView(APIView):
    """POST to remove Subsidiaries Purchase rows. Administrators only, which
    is the only role that reaches this register at all."""
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        _stamp_user(request)
        return _bulk_delete(request, GspSubsidiariesPurchase.objects.all(),
                            SUBSIDIARIES_FILTERS, SUBSIDIARIES_SEARCH_FIELDS,
                            SUBSIDIARIES_NOUN)


class SubsidiariesDashboardView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        queryset = _apply_filters(GspSubsidiariesPurchase.objects.all(),
                                  request.query_params, SUBSIDIARIES_FILTERS)
        payload = analytics.subsidiaries_dashboard(queryset)
        payload["as_of"] = timezone.localdate().isoformat()
        return Response(payload)


class SubsidiariesCardsView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        queryset = _apply_filters(GspSubsidiariesPurchase.objects.all(),
                                  request.query_params, SUBSIDIARIES_FILTERS)
        return Response({"success": True,
                         "cards": analytics.cards(queryset),
                         "as_of": timezone.localdate().isoformat()})


class SubsidiariesPanelView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        return _panel_view(request, GspSubsidiariesPurchase.objects.all(),
                           SUBSIDIARIES_DIMENSIONS, SUBSIDIARIES_FILTERS)


class SubsidiariesFiltersView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        return Response(analytics.filter_options(
            GspSubsidiariesPurchase.objects.all(), SUBSIDIARIES_FILTERS))


class SubsidiariesOptionsView(APIView):
    """GET ?field=country|uom|vendor — the Add/Edit card's searchable
    dropdowns."""
    permission_classes = [roles.GspAdminPermission]

    def get(self, request):
        return _pick_list(request, GspModule.SUBSIDIARIES,
                          GspSubsidiariesPurchase.objects.all())


class SubsidiariesUploadView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _upload_view(request, SUBSIDIARIES_UPLOAD)


class SubsidiariesUploadConfirmView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _confirm_view(request, SUBSIDIARIES_UPLOAD)


class SubsidiariesUploadCancelView(APIView):
    permission_classes = [roles.GspAdminPermission]

    def post(self, request):
        return _cancel_view(request, SUBSIDIARIES_UPLOAD)


# ═══════════════════════════════════════════════════════════════════════════
# 3b. CATEGORY HEAD AND VENDOR MASTERS — one list per purchase register
# ═══════════════════════════════════════════════════════════════════════════
#
# ``?module=domestic`` or ``?module=subsidiaries`` on every request. Reads are
# open to both roles (a Buyer editing a row is choosing a Category Head);
# writes are administrators only.

class _ModuleMasterViewSet(viewsets.ModelViewSet):
    search_fields = ("name",)

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [roles.GspModulePermission()]
        return [roles.GspAdminPermission()]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        _stamp_user(request)

    def module(self):
        value = (self.request.query_params.get("module") or "").strip()
        return value if value in GspModule.values else GspModule.DOMESTIC

    def get_queryset(self):
        queryset = self.queryset.model.objects.filter(module=self.module())
        term = (self.request.query_params.get("search") or "").strip()
        if term:
            clause = Q()
            for field in self.search_fields:
                clause |= Q(**{"{}__icontains".format(field): term})
            queryset = queryset.filter(clause)
        return queryset.order_by("name")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["module"] = self.module()
        return context

    def list(self, request, *args, **kwargs):
        if request.query_params.get("all") == "1":
            # Every name, unpaginated — the dropdowns and the corrections
            # panel want the whole list.
            data = self.get_serializer(self.get_queryset(), many=True).data
            return Response({"count": len(data), "results": data})
        page, meta = _paginate(self.get_queryset(), request.query_params)
        meta["results"] = self.get_serializer(page, many=True).data
        return Response(meta)

    def perform_create(self, serializer):
        serializer.save(module=self.module())

    def perform_destroy(self, instance):
        instance.soft_delete(self.request.user.get_username())


class GspCategoryMasterViewSet(_ModuleMasterViewSet):
    queryset = GspCategoryMaster.objects.all()
    serializer_class = GspCategoryMasterSerializer
    search_fields = ("name", "description")

    @action(detail=False, methods=["post"], url_path="seed")
    def seed(self, request):
        """
        Fill the master from the Category Heads already in the register.

        The one-click start for a fresh master: every distinct value that is
        not in it yet (compared ignoring case and spacing) is added. Only the
        Domestic register has the column, so on Subsidiaries this adds nothing.
        """
        module = self.module()
        if module != GspModule.DOMESTIC:
            return Response({"success": True, "added": 0,
                             "message": "The Subsidiaries sheet has no Category "
                                        "Head column to read from."})
        known = {category_master.key(n) for n in category_master.names(module)}
        added = 0
        values = (GspDomesticPurchase.objects.exclude(amended_head="")
                  .values_list("amended_head", flat=True).distinct())
        for value in sorted(set(values), key=str.casefold):
            name = " ".join(value.split())
            if name and category_master.key(name) not in known:
                GspCategoryMaster.objects.create(module=module, name=name[:100])
                known.add(category_master.key(name))
                added += 1
        return Response({"success": True, "added": added,
                         "message": "{} Category Head{} added from the records."
                                    .format(added, "" if added == 1 else "s")})


class GspVendorMasterViewSet(_ModuleMasterViewSet):
    queryset = GspVendorMaster.objects.all()
    serializer_class = GspVendorMasterSerializer
    search_fields = ("name", "vendor_code", "gstin", "contact_person", "city")

    @action(detail=False, methods=["post"], url_path="seed")
    def seed(self, request):
        """Fill the master from the vendor names already in the register."""
        module = self.module()
        model = (GspDomesticPurchase if module == GspModule.DOMESTIC
                 else GspSubsidiariesPurchase)
        known = {category_master.key(n) for n in
                 GspVendorMaster.objects.filter(module=module)
                 .values_list("name", flat=True)}
        added = 0
        values = model.objects.exclude(vendor="").values_list("vendor", flat=True).distinct()
        for value in sorted(set(values), key=str.casefold):
            name = " ".join(value.split())
            if name and category_master.key(name) not in known:
                GspVendorMaster.objects.create(module=module, name=name[:300])
                known.add(category_master.key(name))
                added += 1
        return Response({"success": True, "added": added,
                         "message": "{} vendor{} added from the records."
                                    .format(added, "" if added == 1 else "s")})


# ═══════════════════════════════════════════════════════════════════════════
# 4. LEASE MANAGEMENT — ORIX and MIZZO, administrators only, throughout
# ═══════════════════════════════════════════════════════════════════════════
#
# One set of views for both lease registers, bound to a register in urls.py
# with ``as_view(register=...)``. Everything that differs — model, columns,
# the columns the cards sum, the upsert key — is on the LeaseRegister, so the
# two cannot drift into different rules. There is no row scope: like
# Subsidiaries, a lease sheet has no per-user ownership, and the permission
# class alone decides.

class _LeaseView(APIView):
    permission_classes = [roles.GspAdminPermission]
    register = None

    def scope(self):
        return self.register.model.objects.all()

    def filtered(self, request):
        return _apply_filters(self.scope(), request.query_params,
                              self.register.filters)


class LeaseRowsView(_LeaseView):
    def get(self, request):
        reg, params = self.register, request.query_params
        queryset = self.filtered(request)
        queryset = _apply_search(queryset, params, reg.search_fields)
        queryset = _apply_ordering(queryset, params, reg.columns)

        page, meta = _paginate(queryset, params)
        meta["results"] = reg.serializer(page, many=True).data
        # The lease sums ride along in the same aggregate, so the records
        # page's summary tiles follow the grid's filter without a second call.
        meta["totals"] = analytics.cards(queryset, reg.measures, reg.card_sums)
        meta["is_admin"] = True
        return Response(meta)


class LeaseSaveView(_LeaseView):
    def post(self, request):
        reg = self.register
        return _save_rows(request, self.scope(), reg.model, reg.columns,
                          set(reg.fields))


class LeaseCreateView(_LeaseView):
    def post(self, request):
        reg = self.register
        return _create_row(request, reg.columns, reg.serializer, reg.title)


class LeaseBulkDeleteView(_LeaseView):
    def post(self, request):
        _stamp_user(request)
        reg = self.register
        return _bulk_delete(request, self.scope(), reg.filters,
                            reg.search_fields, reg.title)


class LeaseCardsView(_LeaseView):
    """
    The primary three cards, the lease cards, and the lifecycle strip — all
    for the page's own filter, so every one of them recalculates on each
    filter change.
    """

    def get(self, request):
        reg = self.register
        queryset = self.filtered(request)
        return Response({
            "success": True,
            "cards": analytics.cards(queryset, reg.measures, reg.card_sums),
            "timeline": analytics.stage_timeline(queryset, reg.stages),
            "as_of": timezone.localdate().isoformat(),
        })


class LeasePanelView(_LeaseView):
    def get(self, request):
        reg = self.register
        return _panel_view(request, self.scope(), reg.dimensions, reg.filters,
                           measures=reg.measures)


class LeaseFiltersView(_LeaseView):
    def get(self, request):
        return Response(analytics.filter_options(self.scope(),
                                                 self.register.filters))


class LeaseUploadView(_LeaseView):
    def post(self, request):
        return _upload_view(request, self.register.upload)


class LeaseUploadConfirmView(_LeaseView):
    def post(self, request):
        return _confirm_view(request, self.register.upload)


class LeaseUploadCancelView(_LeaseView):
    def post(self, request):
        return _cancel_view(request, self.register.upload)
