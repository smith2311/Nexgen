"""Every stage transition an EPCG request can make.

Views call these; nothing else moves `stage`. Each function validates, mutates,
writes the audit event and fires the notification in one transaction, so a
request cannot end up advanced-but-unlogged or logged-but-unnotified.

═══════════════════════════════════════════════════════════════════════════════
HOW STAGE 3 RESOLVES  (the part of the brief that needed reconciling)
═══════════════════════════════════════════════════════════════════════════════

The brief says three things that cannot all be literally true at once:

  (a) Import's "Reject (Final)" *terminates the request*.
  (b) GST "can act regardless of Import's status".
  (c) "a GST Approve overrides an Import rejection".

If (a) terminated the request on the spot there would be nothing left for GST
to override, and (b) and (c) would be dead letters. So the rule implemented
here, confirmed with the product owner, is:

  * GST is the decisive voice. It is the department that files the licence and
    carries the liability, so its decision always moves the request.
  * An Import rejection is recorded and shown, but leaves the request in Stage
    3 awaiting GST. That is what makes the override in (c) reachable.
  * An Import rectification bounces to Purchase immediately, because that is
    about fixing paperwork and there is no value in holding it.
  * Once GST moves the request out of Stage 3, Import can no longer act on it —
    `roles.can_decide` requires the parallel stage, so a late click is refused
    rather than silently applied to a request that has moved on.

A GST approval over any negative Import decision is an override: it needs a
reason, and it is logged as `gst_override` in its own right.
"""
import re

from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.utils import timezone

from .. import roles
from ..models import (
    EPCGApproval, EPCGAuditEvent, EPCGDocument, EPCGPartBVersion,
    EPCGPartI, EPCGRequest,
)
from . import notifications
from . import part_i as part_i_service
from . import part_ii as part_ii_service
from . import part_iii as part_iii_service


class WorkflowError(Exception):
    """A transition that is not legal from the request's current state.

    Raised rather than returned so a view cannot forget to check: the
    transaction rolls back and the caller turns it into a 400 or a message.
    """


# ═════════════════════════════════════════════════════════════════════════════
# AUDIT
# ═════════════════════════════════════════════════════════════════════════════

def log(req, action, user, summary="", detail=None, role=None):
    """Append one audit event. Never updated, never deleted."""
    return EPCGAuditEvent.objects.create(
        request=req,
        action=action,
        actor=user if (user and user.is_authenticated) else None,
        actor_email=(getattr(user, "email", "") or ""),
        actor_role=role or (roles.primary_role(user) or ""),
        rectification_round=req.rectification_round,
        summary=summary,
        detail=detail or {},
    )


def log_field_changes(req, user, before, after, skip=()):
    """One event per changed field, so the drawer can show a real diff.

    Only fires after the first save — the brief asks for "every field change
    after first save", and logging the initial population of an empty form
    would bury the changes that matter under fifty creation entries.
    """
    events = []
    for field, old_value in before.items():
        if field in skip:
            continue
        new_value = after.get(field)
        if str(old_value or "") == str(new_value or ""):
            continue
        events.append(EPCGAuditEvent(
            request=req,
            action="field_changed",
            actor=user if (user and user.is_authenticated) else None,
            actor_email=(getattr(user, "email", "") or ""),
            actor_role=roles.primary_role(user) or "",
            rectification_round=req.rectification_round,
            summary=f"{field} changed",
            detail={"field": field,
                    "from": str(old_value or ""),
                    "to": str(new_value or "")},
        ))
    if events:
        EPCGAuditEvent.objects.bulk_create(events)
    return events


# ═════════════════════════════════════════════════════════════════════════════
# REQUEST NUMBERING
# ═════════════════════════════════════════════════════════════════════════════

def next_request_no():
    """EPCG-YYYY-NNNN, restarting each Indian financial year.

    Read inside the creating transaction with a row lock on the latest row, so
    two people pressing New Request at once cannot take the same number.
    Merged applications draw from the same sequence, so a group number is
    never also a request number.
    """
    from ..models import EPCGMergeGroup

    today = timezone.localdate()
    fy = today.year if today.month >= 4 else today.year - 1
    prefix = f"EPCG-{fy}-"

    def last(model, field):
        return (model.all_objects
                .filter(**{f"{field}__startswith": prefix})
                .order_by(f"-{field}")
                .values_list(field, flat=True)
                .first())

    seq = max((int(no.rsplit("-", 1)[1])
               for no in (last(EPCGRequest, "request_no"),
                          last(EPCGMergeGroup, "group_no")) if no),
              default=0) + 1
    return f"{prefix}{seq:04d}"


# ═════════════════════════════════════════════════════════════════════════════
# STAGE 1 — PRODUCTION
# ═════════════════════════════════════════════════════════════════════════════

@transaction.atomic
def create_request(user, **fields):
    if not roles.can_create(user):
        raise WorkflowError("Only the Production department can create a request.")

    req = EPCGRequest.objects.create(
        request_no=next_request_no(),
        stage=EPCGRequest.STAGE_DRAFT,
        **fields,
    )
    log(req, "created", user, f"Request {req.request_no} created")
    return req


@transaction.atomic
def save_draft(req, user, before=None):
    """Persist an in-progress Part A. Field-level diffs go to the audit trail."""
    if not roles.can_edit_part_a(user, req):
        raise WorkflowError("This request is no longer editable by Production.")

    req.save()
    if before:
        log_field_changes(req, user, before, _part_a_snapshot(req))
    log(req, "draft_saved", user, "Draft saved")
    return req


def record_indent_source(req, user, source):
    """Note whether the indent came from SAP or was keyed by hand.

    There is no SAP connector on this platform yet — the button is disabled in
    the UI pending one — so in practice every indent is manual today. The brief
    asks for manual entry to be flagged, and this is that flag; it is written
    to the row as well as the trail so the list and Part I can show it without
    replaying the audit history.
    """
    req.indent_source = source
    action = ("sap_fetch" if source == EPCGRequest.INDENT_SOURCE_SAP
              else "sap_manual")
    summary = ("Indent fetched from SAP" if source == EPCGRequest.INDENT_SOURCE_SAP
               else f"Indent {req.indent_no or '(blank)'} entered manually")
    log(req, action, user, summary)


# How far ahead of today an Indent Date may be set. The form's date picker
# stops at the same limit; this is the check a hand-posted value cannot skip.
INDENT_DATE_MAX_MONTHS = 6


def indent_date_max(today=None):
    """Latest Indent Date Part A will accept: today plus six months."""
    return (today or timezone.localdate()) + relativedelta(months=INDENT_DATE_MAX_MONTHS)


def _fy_start(day):
    """Start year of the Indian financial year (April–March) holding `day`."""
    return day.year if day.month >= 4 else day.year - 1


def _fy_label(start):
    return f"{start}-{(start + 1) % 100:02d}"


def export_year_choices(today=None):
    """Financial years for "Expected year of export", as (label, enabled).

    A year is enabled when it starts on or before the six-month limit; the few
    after it are listed but disabled, so the picker shows where the cut-off is.
    """
    today = today or timezone.localdate()
    first, last = _fy_start(today), _fy_start(indent_date_max(today))
    return [(_fy_label(y), y <= last) for y in range(first, last + 3)]


def _export_year_too_far(value):
    match = re.match(r"\s*(\d{4})", value or "")
    return bool(match) and int(match.group(1)) > _fy_start(indent_date_max())


def validate_part_a(req):
    """Everything that must be true before Production may submit.

    Returns a list of human-readable problems; empty means good to go. A list
    rather than a raise, because the form shows all of them at once instead of
    making the user rediscover them one submit at a time.
    """
    problems = []
    if not req.company_id:
        problems.append("Entity / Company is required.")
    if not req.indent_no:
        problems.append("Indent No. is required.")
    if not req.indent_date:
        problems.append("Indent Date is required.")
    elif req.indent_date > indent_date_max():
        problems.append(
            f"Indent Date cannot be more than {INDENT_DATE_MAX_MONTHS} months "
            f"from today (latest {indent_date_max():%d %b %Y}).")
    if _export_year_too_far(req.expected_export_year):
        problems.append(
            f"Expected year of export must fall within {INDENT_DATE_MAX_MONTHS} "
            f"months from today.")
    if not req.machinery.exists():
        problems.append("At least one machinery requirement row is required.")
    for row in req.machinery.all():
        if not row.description:
            problems.append(f"Row {row.row_no}: Description is required.")
        if not row.goods_type:
            problems.append(f"Row {row.row_no}: Type of Goods is required.")
    if not req.indent_raised_by:
        problems.append("Indent Raised By is required.")
    if not req.production_incharge_name:
        problems.append("Production In-Charge name is required.")
    if not req.plant_head_name:
        problems.append("Plant Head name is required.")
    if not req.hod_assignee_email:
        problems.append("An HOD / reporting head must be assigned.")
    elif not req.hod_assignee_id:
        problems.append(
            f"{req.hod_assignee_email} is not an active user of this "
            f"platform, so they could not open the request to approve it.")
    elif req.hod_assignee.username == req.created_by:
        problems.append("You cannot name yourself as the approving HOD.")
    if not req.purchase_assignee_email:
        problems.append("A Purchase person must be assigned.")
    # If the goods are exported by another entity, that entity must be named —
    # the licence application is refused without it.
    if req.exported_by_self == "False" and not req.other_entity_name:
        problems.append("Name the entity that exports the goods.")
    return problems


@transaction.atomic
def submit_part_a(req, user):
    """Production submits Part A. It goes to the HOD, never straight to
    Purchase — and a corrected Part A goes back through the HOD too, because
    what the HOD approved is no longer what is on the form."""
    if not roles.can_edit_part_a(user, req):
        raise WorkflowError("This request is no longer editable by Production.")

    problems = validate_part_a(req)
    if problems:
        raise WorkflowError(" ".join(problems))

    resubmission = req.stage == EPCGRequest.STAGE_PART_A_RECTIFICATION
    req.stage = EPCGRequest.STAGE_HOD
    if not req.submitted_at:
        req.submitted_at = timezone.now()
    req.save(update_fields=["stage", "submitted_at", "updated_at"])

    note = " after rectification" if resubmission else ""
    log(req, "submitted_to_hod", user,
        f"Submitted to {req.hod_assignee_email} for HOD approval{note}")
    notifications.notify_hod_assigned(req, resubmission=resubmission)
    return req


# ═════════════════════════════════════════════════════════════════════════════
# STAGE 1b — HOD / REPORTING HEAD
# ═════════════════════════════════════════════════════════════════════════════

@transaction.atomic
def record_hod_decision(req, user, decision, remark=""):
    """HOD approves Part A (on to Purchase), rejects the request outright, or
    sends Part A back to Production for rectification."""
    if not roles.can_decide_hod(user, req):
        raise WorkflowError(
            "You are not the assigned HOD for this request, "
            "or it is not awaiting HOD approval.")
    if decision not in dict(EPCGApproval.DECISION_CHOICES):
        raise WorkflowError("Unknown decision.")

    remark = (remark or "").strip()
    if decision != EPCGApproval.DECISION_APPROVED and not remark:
        raise WorkflowError("A remark is required for this decision.")

    # Defensive: can_decide_hod already requires STAGE_HOD, and every decision
    # moves the request out of it, so a second row here means a double post.
    if req.latest_hod_approval() is not None:
        raise WorkflowError("You have already recorded a decision for this round.")

    approval = EPCGApproval.objects.create(
        request=req,
        role=EPCGApproval.ROLE_HOD,
        decision=decision,
        remark=remark,
        rectification_round=req.rectification_round,
        part_a_round=req.part_a_round,
        decided_by=user if user.is_authenticated else None,
        decided_by_email=(user.email or ""),
    )
    log(req, f"hod_{decision}", user,
        remark or dict(EPCGApproval.DECISION_CHOICES)[decision],
        role=roles.ROLE_HOD)

    if decision == EPCGApproval.DECISION_APPROVED:
        _release_to_purchase(req, user)
    elif decision == EPCGApproval.DECISION_RECTIFICATION:
        _return_part_a(req, remark, by_label=roles.ROLE_LABELS[roles.ROLE_HOD])
    else:
        _terminate(req, user, remark)
    return approval


def _release_to_purchase(req, user):
    # A request Import or GST had already bounced is still in that Part B
    # rectification round, so it goes back to the rectification queue rather
    # than looking like fresh work.
    req.stage = (EPCGRequest.STAGE_RECTIFICATION if req.rectification_round
                 else EPCGRequest.STAGE_PURCHASE)
    req.hod_approved_at = timezone.now()
    req.save(update_fields=["stage", "hod_approved_at", "updated_at"])

    log(req, "submitted_to_purchase", user,
        f"HOD approved; sent to {req.purchase_assignee_email}",
        role=roles.ROLE_HOD)
    notifications.notify_purchase_assigned(req)


def _return_part_a(req, remark, by_label):
    req.part_a_round += 1
    req.stage = EPCGRequest.STAGE_PART_A_RECTIFICATION
    req.save(update_fields=["stage", "part_a_round", "updated_at"])
    notifications.notify_part_a_rectification(req, by_label, remark)


# ═════════════════════════════════════════════════════════════════════════════
# STAGE 2 — PURCHASE
# ═════════════════════════════════════════════════════════════════════════════

def validate_part_b(req):
    problems = validate_purchase_orders(req)
    if not req.capital_goods.exists():
        problems.append("At least one capital goods row is required.")
    if not req.import_assignee_email:
        problems.append("An Import department reviewer must be assigned.")
    if not req.gst_assignee_email:
        problems.append("A GST person must be assigned.")

    # All three PDFs, for the round now being submitted.
    present = set(req.documents.filter(is_current=True)
                  .values_list("doc_type", flat=True))
    for doc_type in EPCGDocument.REQUIRED:
        if doc_type not in present:
            label = dict(EPCGDocument.DOC_CHOICES)[doc_type]
            problems.append(f"{label} PDF is required.")
    return problems


# What every PO row needs before Part B can be submitted. The Proforma
# Invoice and every date are optional: a PO from SAP carries no PI.
PO_REQUIRED = (
    ("po_no", "Purchase Order No."),
    ("supplier_name_address", "Name & Address of Supplier"),
    ("country", "Country"),
    ("port_id", "Port"),
)


def validate_purchase_orders(req):
    """Problems with the PO grid, one message per row so Purchase can see
    which PO is incomplete — after a bulk upload that is usually several."""
    orders = list(req.purchase_orders.all())
    if not orders:
        return ["At least one purchase order is required."]
    problems = []
    seen = {}
    for po in orders:
        label = f"PO row {po.row_no}" + (f" ({po.po_no})" if po.po_no else "")
        missing = [name for field, name in PO_REQUIRED
                   if not getattr(po, field)]
        if missing:
            problems.append(f"{label}: {', '.join(missing)} required.")
        key = (po.po_no or "").strip().casefold()
        if key:
            if key in seen:
                problems.append(f"PO No. {po.po_no} is listed twice "
                                f"(rows {seen[key]} and {po.row_no}).")
            else:
                seen[key] = po.row_no
    return problems


@transaction.atomic
def send_back_part_a(req, user, remark):
    """Purchase finds something missing or wrong in Part A and returns it to
    the Production member who filled it. Part A becomes editable again, and on
    resubmission it goes back through the HOD."""
    if not roles.can_send_back_part_a(user, req):
        raise WorkflowError("You cannot act on this request.")
    remark = (remark or "").strip()
    if not remark:
        raise WorkflowError(
            "A remark is required when sending Part A back for rectification.")

    EPCGApproval.objects.create(
        request=req,
        role=EPCGApproval.ROLE_PURCHASE,
        decision=EPCGApproval.DECISION_RECTIFICATION,
        remark=remark,
        rectification_round=req.rectification_round,
        part_a_round=req.part_a_round,
        decided_by=user if user.is_authenticated else None,
        decided_by_email=(user.email or ""),
    )
    log(req, "purchase_rectification", user, remark, role=roles.ROLE_PURCHASE)
    _return_part_a(req, remark,
                   by_label=roles.ROLE_LABELS[roles.ROLE_PURCHASE])
    return req


@transaction.atomic
def submit_to_parallel(req, user):
    """Approve Part B and fan out to Import and GST at the same time."""
    if not roles.can_edit_part_b(user, req):
        raise WorkflowError("You cannot act on this request.")

    problems = validate_part_b(req)
    if problems:
        raise WorkflowError(" ".join(problems))

    # Freeze what is being submitted before the stage moves, so a later
    # rectification can be compared against exactly this.
    req.part_b_version += 1
    EPCGPartBVersion.objects.create(
        request=req,
        version=req.part_b_version,
        rectification_round=req.rectification_round,
        submitted_by=user if user.is_authenticated else None,
        payload=_part_b_snapshot(req),
    )

    req.stage = EPCGRequest.STAGE_PARALLEL
    req.save(update_fields=["stage", "part_b_version", "updated_at"])

    round_note = (f" (rectification round {req.rectification_round})"
                  if req.rectification_round else "")
    log(req, "submitted_to_parallel", user,
        f"Sent to Import and GST for parallel approval{round_note}")
    notifications.notify_parallel_approvers(req)
    return req


# ═════════════════════════════════════════════════════════════════════════════
# STAGE 3 — PARALLEL APPROVAL
# ═════════════════════════════════════════════════════════════════════════════

@transaction.atomic
def record_decision(req, user, role, decision, remark="", override_reason=""):
    """Record an Import or GST decision and move the request if it should move.

    See the module docstring for why an Import rejection waits for GST while a
    GST decision is always decisive.
    """
    if not roles.can_decide(user, req, role):
        raise WorkflowError(
            "You are not the assigned reviewer for this request, "
            "or it is not awaiting approval.")

    if decision in (EPCGApproval.DECISION_REJECTED,
                    EPCGApproval.DECISION_RECTIFICATION) and not (remark or "").strip():
        raise WorkflowError("A remark is required for this decision.")

    # One decision per reviewer per round. Re-deciding would leave two rows
    # claiming to be the current position for the same round.
    if req.latest_approval(role) is not None:
        raise WorkflowError("You have already recorded a decision for this round.")

    other_role = (roles.ROLE_GST if role == roles.ROLE_IMPORT else roles.ROLE_IMPORT)
    other = req.latest_approval(other_role)

    # An override is a GST approval standing on top of a negative Import
    # decision. It is the one action that discards another department's
    # position, so it may not be silent.
    is_override = bool(
        role == roles.ROLE_GST
        and decision == EPCGApproval.DECISION_APPROVED
        and other is not None
        and other.decision != EPCGApproval.DECISION_APPROVED
    )
    if is_override and not (override_reason or "").strip():
        raise WorkflowError(
            "An override reason is required to approve over the "
            "Import department's decision.")

    approval = EPCGApproval.objects.create(
        request=req,
        role=role,
        decision=decision,
        remark=(remark or "").strip(),
        rectification_round=req.rectification_round,
        decided_by=user if user.is_authenticated else None,
        decided_by_email=(user.email or ""),
        is_override=is_override,
        override_reason=(override_reason or "").strip(),
    )

    log(req, f"{role}_{decision}", user,
        approval.remark or dict(EPCGApproval.DECISION_CHOICES)[decision],
        role=role)
    if is_override:
        log(req, "gst_override", user,
            f"Approved over Import '{other.get_decision_display()}': "
            f"{approval.override_reason}",
            detail={"overrode": other.decision,
                    "reason": approval.override_reason},
            role=role)

    _advance_after_decision(req, user, role, decision, approval, other)
    return approval


def _advance_after_decision(req, user, role, decision, approval, other):
    """Move the request, if this decision is enough to move it."""
    # Either reviewer can send it back for correction, and that takes effect
    # at once — it is about fixing paperwork, not about who outranks whom.
    if decision == EPCGApproval.DECISION_RECTIFICATION:
        _bounce_to_purchase(req, user, role, approval.remark)
        return

    if role == roles.ROLE_GST:
        if decision == EPCGApproval.DECISION_REJECTED:
            _terminate(req, user, approval.remark)
        else:
            # GST approved. Import is either already green or has been
            # overridden above; both mean Part I can start.
            _open_part_i(req, user)
        return

    # Import approved. The request advances only once GST agrees too — GST is
    # the filer. An Import rejection deliberately does NOT terminate here; it
    # stands recorded and waits, so GST retains the override the brief asks for.
    if (decision == EPCGApproval.DECISION_APPROVED
            and other is not None
            and other.decision == EPCGApproval.DECISION_APPROVED):
        _open_part_i(req, user)


def _bounce_to_purchase(req, user, role, remark):
    req.rectification_round += 1
    req.stage = EPCGRequest.STAGE_RECTIFICATION
    req.save(update_fields=["stage", "rectification_round", "updated_at"])
    notifications.notify_rectification(req, role, remark)


def _terminate(req, user, remark):
    req.stage = EPCGRequest.STAGE_REJECTED
    req.completed_at = timezone.now()
    req.save(update_fields=["stage", "completed_at", "updated_at"])
    notifications.notify_rejected_final(req, remark)


def _open_part_i(req, user):
    req.stage = EPCGRequest.STAGE_GST_PART_I
    req.save(update_fields=["stage", "updated_at"])
    # Created empty here rather than on first save, so Stage 4 always has a row
    # to bind a form to and the template needs no "does it exist yet" branch.
    EPCGPartI.objects.get_or_create(request=req)
    notifications.notify_part_i_ready(req)


# ═════════════════════════════════════════════════════════════════════════════
# STAGE 4 — GST, PART I
# ═════════════════════════════════════════════════════════════════════════════
#
# Every Stage 4 action works on an EPCG application: the request alone, or
# every request merged with it (EPCGMergeGroup). Each member keeps its own
# sheet; the licence block is written to all of them, so they cannot drift
# apart and a demerge leaves each holding what it was filed under.

class PartIInvalid(WorkflowError):
    """Part I failed validation. Carries the field-level errors so the screen
    can mark the exact cell rather than show one message for the sheet."""

    def __init__(self, errors):
        self.errors = errors
        super().__init__(errors[0]["message"] if errors else "Part I is invalid.")


def members_of(req):
    """The requests filed together with `req`, itself included."""
    part_i = getattr(req, "part_i", None)
    if part_i is not None and part_i.merge_group_id:
        return list(part_i.merge_group.members())
    return [req]


def _pair_sheets(members, sheets):
    """Each member with the sheet the screen sent for it.

    The screen must send exactly the members it was given: a sheet missing or
    extra means the application was merged or demerged in another tab, and
    saving half of it would file a different application than the one shown.
    """
    by_id = {}
    for sheet in sheets or []:
        try:
            by_id[int(sheet.get("request_id"))] = sheet
        except (TypeError, ValueError, AttributeError):
            continue
    if set(by_id) != {m.pk for m in members}:
        raise WorkflowError("This application has changed since it was "
                            "opened. Reload the page and try again.")
    return [(m, by_id[m.pk]) for m in members]


def _validate(pairs, licence, final):
    """Every sheet's errors, tagged with the sheet they belong to, plus the
    licence block's. On a merged application each message names its request,
    since the same row number exists on every sheet."""
    many = len(pairs) > 1
    errors = []
    for index, (member, sheet) in enumerate(pairs):
        for e in part_i_service.validate(sheet.get("header"), sheet.get("rows"),
                                         final=final,
                                         purchase_orders=sheet.get("purchase_orders")):
            if many:
                e["message"] = f"{member.request_no} · {e['message']}"
            errors.append({**e, "sheet": index})
    errors += [{**e, "sheet": None}
               for e in part_i_service.validate_licence(licence, final=final)]
    return errors


def _require(members, check, message):
    for member in members:
        if not check(member):
            raise WorkflowError(message)


@transaction.atomic
def save_part_i(req, user, sheets, licence):
    """Save Draft — stores every sheet as typed; the stage does not move."""
    members = members_of(req)
    _require(members, lambda m: roles.can_fill_part_i(user, m),
             "You cannot fill Part I for this request.")
    pairs = _pair_sheets(members, sheets)
    errors = _validate(pairs, licence, final=False)
    if errors:
        raise PartIInvalid(errors)

    for member, sheet in pairs:
        part_i_service.apply_licence(member.part_i, licence)
        part_i_service.apply(member.part_i, sheet.get("header"),
                             sheet.get("rows"), user,
                             purchase_orders=sheet.get("purchase_orders"))
        log(member, "part_i_saved", user, "Part I saved as draft",
            role=roles.ROLE_GST)
    return members


@transaction.atomic
def finalise(req, user, sheets, licence):
    """Submit — register the licence and close every request it covers.

    The licence number may still be blank: DGFT issues it after the
    application, so the register row is written with status "Application
    Submitted" and the number is added later through `update_licence`.
    """
    from ..models import EPCGLicenseRegister

    members = members_of(req)
    _require(members, lambda m: roles.can_fill_part_i(user, m),
             "You cannot submit Part I for this request.")
    pairs = _pair_sheets(members, sheets)
    errors = _validate(pairs, licence, final=True)
    if errors:
        raise PartIInvalid(errors)

    group = members[0].part_i.merge_group
    for member, sheet in pairs:
        part_i = member.part_i
        part_i_service.apply_licence(part_i, licence)
        part_i_service.apply(part_i, sheet.get("header"), sheet.get("rows"),
                             user, purchase_orders=sheet.get("purchase_orders"))
        part_i_service.mark_submitted(part_i)

        EPCGLicenseRegister.objects.update_or_create(
            request=member,
            defaults=part_i_service.register_defaults(part_i, member))

        member.stage = EPCGRequest.STAGE_COMPLETED
        member.completed_at = timezone.now()
        member.save(update_fields=["stage", "completed_at", "updated_at"])

        summary = (f"Registered under licence {part_i.epcg_license_no}"
                   if part_i.epcg_license_no
                   else f"Registered — {part_i.license_status}")
        if group is not None:
            summary += f" (EPCG application {group.group_no})"
        log(member, "finalised", user, summary, role=roles.ROLE_GST)
        notifications.notify_completed(member)
    return members


@transaction.atomic
def update_licence(req, user, licence):
    """Add or correct the licence particulars after submit, on every request
    of the application. Everything else on the register stays as filed."""
    members = members_of(req)
    _require(members, lambda m: roles.can_update_licence(user, m),
             "You cannot update this licence.")
    errors = [{**e, "sheet": None}
              for e in part_i_service.validate_licence(licence, final=True)]
    if errors:
        raise PartIInvalid(errors)

    fields = list(part_i_service.LICENCE_FIELDS)
    for member in members:
        part_i = member.part_i
        before = {f: str(getattr(part_i, f) or "") for f in fields}
        part_i_service.apply_licence(part_i, licence)
        part_i.save(update_fields=fields + LICENCE_FILE_FIELDS
                    + ["license_status", "updated_at"])

        # The reverse one-to-one raises a subclass of AttributeError when absent.
        register = getattr(member, "license_register", None)
        if register is not None:
            register.license_no = part_i.epcg_license_no
            register.license_date = part_i.epcg_license_date
            register.application_file_no = part_i.application_file_no
            register.application_file_date = part_i.application_file_date
            register.license_status = part_i.license_status
            register.save(update_fields=[
                "license_no", "license_date", "application_file_no",
                "application_file_date", "license_status", "updated_at"])

        after = {f: str(getattr(part_i, f) or "") for f in fields}
        log(member, "licence_updated", user,
            f"Licence particulars updated — {part_i.license_status}",
            detail={"before": before, "after": after}, role=roles.ROLE_GST)
    return members


# ── licence document ─────────────────────────────────────────────────────────

LICENCE_FILE_FIELDS = ["license_file", "license_file_name", "license_file_size"]
LICENCE_FILE_MAX_BYTES = EPCGDocument.MAX_BYTES
# Any document DGFT may send is accepted (PDF, Excel, a scan); only types a
# browser or the OS would run are refused, since the file is served back
# from the media URL.
LICENCE_FILE_BLOCKED = {
    ".exe", ".bat", ".cmd", ".com", ".msi", ".scr", ".dll", ".jar", ".js",
    ".vbs", ".ps1", ".sh", ".php", ".html", ".htm", ".svg", ".xhtml",
}
MAIL_MAX_RECIPIENTS = 20


def _can_attach(user, member):
    return (roles.can_fill_part_i(user, member)
            or roles.can_update_licence(user, member))


@transaction.atomic
def attach_licence_file(req, user, upload):
    """Attach (or replace) the licence document on every request of the
    application. Only once a licence number has been saved — the document is
    the licence, and without its number there is nothing to attach it to."""
    import os

    members = members_of(req)
    _require(members, lambda m: _can_attach(user, m),
             "You cannot attach the licence document to this request.")
    if upload is None:
        raise WorkflowError("Choose the licence document to upload.")
    primary = members[0].part_i
    if not (primary.epcg_license_no or "").strip():
        raise WorkflowError("Enter and save the EPCG License No. before "
                            "uploading the licence document.")
    name = os.path.basename(upload.name or "")[:255]
    if os.path.splitext(name)[1].lower() in LICENCE_FILE_BLOCKED:
        raise WorkflowError("That file type cannot be attached. Upload the "
                            "licence as a PDF, Excel, Word or image file.")
    if not upload.size:
        raise WorkflowError("The licence document is empty.")
    if upload.size > LICENCE_FILE_MAX_BYTES:
        raise WorkflowError(f"The licence document must be under "
                            f"{LICENCE_FILE_MAX_BYTES // (1024 * 1024)} MB.")

    replaced = bool(primary.license_file)
    primary.license_file.save(name, upload, save=False)
    for member in members:
        part_i = member.part_i
        if part_i.pk != primary.pk:
            part_i.license_file.name = primary.license_file.name
        part_i.license_file_name = name
        part_i.license_file_size = upload.size
        part_i.save(update_fields=LICENCE_FILE_FIELDS + ["updated_at"])
        log(member, "licence_file_uploaded", user,
            f"Licence document {'replaced' if replaced else 'uploaded'}: {name}",
            detail={"file": name, "size": upload.size}, role=roles.ROLE_GST)
    return members


def _clean_emails(values, label):
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    emails = []
    for raw in values or []:
        email = str(raw or "").strip()
        if not email:
            continue
        try:
            validate_email(email)
        except ValidationError:
            raise WorkflowError(f"{label}: “{email}” is not a valid email address.")
        if email.lower() not in (e.lower() for e in emails):
            emails.append(email)
    if len(emails) > MAIL_MAX_RECIPIENTS:
        raise WorkflowError(f"{label}: at most {MAIL_MAX_RECIPIENTS} addresses.")
    return emails


def mail_licence(req, user, to, cc=None, subject="", message=""):
    """Email the attached licence document after the application is
    registered. Recorded on every request of the application."""
    members = members_of(req)
    _require(members, lambda m: roles.can_update_licence(user, m),
             "You cannot email the licence for this request.")
    part_i = members[0].part_i
    if not part_i.license_file:
        raise WorkflowError("Upload the licence document before emailing it.")
    to = _clean_emails(to, "To")
    cc = [e for e in _clean_emails(cc, "CC")
          if e.lower() not in {t.lower() for t in to}]
    if not to:
        raise WorkflowError("Add at least one To address.")
    subject = " ".join((subject or "").split())[:200]
    if not subject:
        raise WorkflowError("Enter a subject.")

    if not notifications.send_licence_document(
            members, part_i, to, cc, subject, (message or "").strip(), user):
        raise WorkflowError("The email could not be sent. Try again, or "
                            "contact the administrator if it keeps failing.")

    for member in members:
        log(member, "licence_mailed", user,
            f"Licence document emailed to {', '.join(to)}"[:500],
            detail={"to": to, "cc": cc, "subject": subject,
                    "file": part_i.license_file_name},
            role=roles.ROLE_GST)
    return members


# ── Part II (Form 2) ─────────────────────────────────────────────────────────

@transaction.atomic
def save_part_ii(req, user, sheets, ic):
    """Save Part II for every request of the application. There is no
    submit: GST saves as goods arrive and the import status follows."""
    members = members_of(req)
    _require(members, lambda m: roles.can_fill_part_ii(user, m),
             "You cannot update Part II for this request.")
    pairs = _pair_sheets(members, sheets)
    many = len(pairs) > 1
    errors = []
    for index, (member, sheet) in enumerate(pairs):
        for e in part_ii_service.validate_rows(member, sheet.get("rows")):
            if many:
                e["message"] = f"{member.request_no} · {e['message']}"
            errors.append({**e, "sheet": index})
    errors += [{**e, "sheet": None} for e in part_ii_service.validate_ic(ic)]
    if errors:
        raise PartIInvalid(errors)

    for member, sheet in pairs:
        part_ii = part_ii_service.apply(member, sheet.get("rows"), ic, user)
        log(member, "part_ii_saved", user,
            f"Part II saved — {part_ii.import_status}",
            detail={"import_status": part_ii.import_status,
                    "ic_approval_status": part_ii.ic_approval_status},
            role=roles.ROLE_GST)
    return members


# ── Part III (Form 3) ────────────────────────────────────────────────────────

@transaction.atomic
def save_part_iii(req, user, sheets, exports, status):
    """Save Part III for every request of the application: each member's
    machine lines, the licence status on all of them and the shipments on
    the first. Like Part II there is no submit; the EO status follows."""
    members = members_of(req)
    _require(members, lambda m: roles.can_fill_part_iii(user, m),
             "You cannot update Part III for this request.")
    pairs = _pair_sheets(members, sheets)
    many = len(pairs) > 1
    errors = []
    for index, (member, sheet) in enumerate(pairs):
        for e in part_iii_service.validate_rows(member, sheet.get("rows")):
            if many:
                e["message"] = f"{member.request_no} · {e['message']}"
            errors.append({**e, "sheet": index})
    errors += [{**e, "sheet": None}
               for e in part_iii_service.validate_exports(exports)]
    errors += [{**e, "sheet": None}
               for e in part_iii_service.validate_status(status)]
    if errors:
        raise PartIInvalid(errors)

    for member, sheet in pairs:
        part_iii_service.apply_lines(member, sheet.get("rows"), status, user)
    part_iii_service.apply_exports(members[0], exports, user)

    # Re-read: the reverse one-to-one caches a Part III that did not exist
    # when the members were loaded.
    members = [EPCGRequest.objects.select_related("part_i").get(pk=m.pk)
               for m in members]
    eo_status = part_iii_service.set_status(members)
    for member in members:
        log(member, "part_iii_saved", user, f"Part III saved — {eo_status}",
            detail={"eo_status": eo_status}, role=roles.ROLE_GST)
    return members


# ── merge / demerge ──────────────────────────────────────────────────────────

@transaction.atomic
def merge(user, request_ids):
    """File two or more Stage 4 requests as one EPCG application.

    Requests may have different indents and POs but must belong to one
    company. Licence particulars already typed on a member carry over to
    all of them; two members with different values are refused rather than
    one silently overwriting the other.
    """
    from ..models import EPCGMergeGroup

    ids = {int(i) for i in request_ids or [] if str(i).isdigit()}
    if len(ids) < 2:
        raise WorkflowError("Select at least two requests to merge.")
    members = list(EPCGRequest.objects.select_for_update()
                   .filter(pk__in=ids).order_by("request_no"))
    if len(members) != len(ids):
        raise WorkflowError("One of the selected requests no longer exists.")
    for member in members:
        if not roles.can_merge(user, member):
            raise WorkflowError(f"{member.request_no} cannot be merged: it must "
                                "be with you for Part I and not already merged.")
    if len({m.company_id for m in members}) > 1:
        raise WorkflowError("Only requests of the same company can be merged.")

    shared = {}
    for field in part_i_service.LICENCE_FIELDS:
        values = {getattr(m.part_i, field) for m in members
                  if getattr(m.part_i, field)}
        if len(values) > 1:
            raise WorkflowError(
                f"The selected requests have different "
                f"{part_i_service.LABELS[field]} values. Make them the same, "
                "or clear them, before merging.")
        shared[field] = values.pop() if values else None

    # The licence document follows the licence number: the members agree on
    # the number (checked above), so whichever has a document lends it to all.
    holder = next((m.part_i for m in members
                   if m.part_i.license_file and shared["epcg_license_no"]), None)

    group = EPCGMergeGroup.objects.create(group_no=next_request_no(),
                                          company_id=members[0].company_id)
    numbers = [m.request_no for m in members]
    for member in members:
        part_i = member.part_i
        part_i.merge_group = group
        for field, value in shared.items():
            setattr(part_i, field, value if value is not None else
                    ("" if field in part_i_service.LICENCE_TEXT else None))
        if holder is not None:
            part_i.license_file.name = holder.license_file.name
            part_i.license_file_name = holder.license_file_name
            part_i.license_file_size = holder.license_file_size
        elif not part_i.epcg_license_no:
            part_i_service.clear_licence_file(part_i)
        part_i.license_status = part_i.current_status
        part_i.save()
        log(member, "merged", user,
            f"Merged into EPCG application {group.group_no}",
            detail={"group_no": group.group_no, "members": numbers},
            role=roles.ROLE_GST)
    return group


@transaction.atomic
def demerge(user, req):
    """Split a merged application back into its requests. Each keeps its
    sheet and the licence particulars typed while merged, and is known by
    its own request number again."""
    if not roles.can_demerge(user, req):
        raise WorkflowError("This application cannot be demerged.")
    group = req.part_i.merge_group
    members = list(group.members())
    for member in members:
        member.part_i.merge_group = None
        member.part_i.save(update_fields=["merge_group", "updated_at"])
        log(member, "demerged", user,
            f"Demerged from EPCG application {group.group_no}",
            detail={"group_no": group.group_no,
                    "members": [m.request_no for m in members]},
            role=roles.ROLE_GST)
    group.soft_delete(getattr(user, "username", None))
    return members


def _iso(value):
    return value.isoformat() if value else ""


# ═════════════════════════════════════════════════════════════════════════════
# SNAPSHOTS
# ═════════════════════════════════════════════════════════════════════════════

def _part_a_snapshot(req):
    return {
        "company": str(req.company or ""),
        "indent_no": req.indent_no,
        "indent_date": req.indent_date,
        "fg_consumed_in": req.fg_consumed_in,
        "exported_by_self": req.exported_by_self,
        "other_entity_name": req.other_entity_name,
        "ce_usfda_available": req.ce_usfda_available,
        "ce_usfda_expected": req.ce_usfda_expected,
        "expected_export_year": req.expected_export_year,
        "production_remarks": req.production_remarks,
        "indent_raised_by": req.indent_raised_by,
        "production_incharge_name": req.production_incharge_name,
        "plant_head_name": req.plant_head_name,
        "hod_assignee_email": req.hod_assignee_email,
        "purchase_assignee_email": req.purchase_assignee_email,
    }


def _part_b_snapshot(req):
    """JSON frozen into EPCGPartBVersion. Dates become strings for JSONField."""
    def d(value):
        return value.isoformat() if value else None

    return {
        "purchase_orders": [
            {
                "row_no": po.row_no,
                "po_no": po.po_no,
                "po_date": d(po.po_date),
                "pi_no": po.pi_no,
                "pi_date": d(po.pi_date),
                "expected_delivery_date": d(po.expected_delivery_date),
                "supplier_name_address": po.supplier_name_address,
                "country": po.country,
                "port": str(po.port or ""),
            }
            for po in req.purchase_orders.select_related("port")
        ],
        "applicant_raised_by": req.applicant_raised_by,
        "purchase_head_name": req.purchase_head_name,
        "import_assignee_email": req.import_assignee_email,
        "gst_assignee_email": req.gst_assignee_email,
        "capital_goods": [
            {
                "row_no": row.row_no,
                "description": row.description,
                "material_code": row.material_code,
                "hsn_code": row.hsn_code,
                "quantity": str(row.quantity or ""),
                "uom": row.uom,
                "price_in_fc": str(row.price_in_fc or ""),
                "currency": row.currency,
                "total_value_in_fc": str(row.total_value_in_fc or ""),
            }
            for row in req.capital_goods.all()
        ],
        "documents": [
            {"doc_type": doc.doc_type, "name": doc.original_name,
             "size": doc.size_bytes}
            for doc in req.documents.filter(is_current=True)
        ],
    }
