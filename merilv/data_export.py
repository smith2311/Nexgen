"""Admin-only Meril-V operational workbook export with filters and user summaries."""

from __future__ import annotations

import ast
import csv
import json
import re
import shutil
import tempfile
import zipfile
from datetime import date, datetime, timezone as datetime_timezone
from decimal import Decimal
from io import TextIOWrapper
from pathlib import PurePosixPath
from typing import Any

from django import forms
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.db.models.fields import DateField, DateTimeField
from django.db.models.fields.files import FileField as DjangoFileField, ImageField as DjangoImageField
from django.utils import timezone
from django.utils.text import slugify
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .models import Entity, PlantMaster
from .rbac import entity_scope, plant_scope, team_scope


MODULES: dict[str, tuple[str, ...]] = {
    "Master data & access": (
        "Entity", "ToolSetting", "SavedLayout", "CompanyMaster",
        "OrganizationMaster", "PlantMaster", "StorageMaster", "PlantOrgMapping",
        "BillingTypeMaster", "SalesTypeMaster", "UserPlantMapping",
        "UserEntityMapping", "UserScope", "PickerManager", "MaterialMaster",
        "CustomerMaster", "CourierMaster", "CustomerCourierMapping", "BoxProfile",
    ),
    "Outbound & delivery": (
        "DeliveryDump", "DeliveryLine", "OutboundSession", "CompletedOutboundDelivery",
        "OperatorFocus", "OutboundScan", "ScanLog", "FinishedDelivery", "DispatchedSerial",
    ),
    "Stock validator": ("ValidationRun", "ValidationRow"),
    "Barcode extractor": ("ScanSession", "ScanRecord"),
    "Branch transfer & receiving": (
        "BranchTransferPlan", "BranchTransferLine", "BranchTransferAllocation",
        "BranchTransferReceipt", "BranchTransferReceiptScan", "BtScanSession",
        "BtScanBox", "BtScan", "ScanLog",
    ),
    "ZVA05": ("Zva05Dump", "Zva05Line", "Zva05Scan", "ScanLog"),
    "Invoice consolidator": ("ConsolidationRun", "ConsolidationRow"),
    "Audit & legacy records": (
        "ActivityLog", "LegacyProfile", "LegacyAuditLog", "LegacyOutboundDraft",
        "LegacyOutboundHistory", "LegacyScanHistory", "LegacyBranchTransferHistory",
        "LegacyMessage", "LegacyMessageReaction", "LegacyUserData", "LegacyVehicle",
        "LegacyPlantOrgMapping", "LegacyUserPlantMapping",
    ),
}

# ScanLog is shared between outbound, ZVA05, branch-transfer receipt and BT
# scanning. Give the single physical table one home in the archive.
MODULES["Outbound & delivery"] = tuple(
    name for name in MODULES["Outbound & delivery"] if name != "ScanLog"
) + ("ScanLog",)
MODULES["Branch transfer & receiving"] = tuple(
    name for name in MODULES["Branch transfer & receiving"] if name != "ScanLog"
)
MODULES["ZVA05"] = tuple(name for name in MODULES["ZVA05"] if name != "ScanLog")

DATE_FIELD_NAMES = (
    "created_at", "scanned_at", "completed_at", "received_at", "uploaded_at",
    "updated_at", "timestamp", "created", "date_created",
)

EXCLUDED_MODULES = {"Master data & access"}

# The foreign-key graph is enough for most filters. These reverse links cover
# session and dump records whose delivery number only exists on their lines.
REVERSE_DELIVERY_PATHS = {
    "DeliveryDump": ("lines__delivery_no",),
    "OutboundSession": ("dump__lines__delivery_no",),
}

# Models which reach a plant through a child or parent relation. Direct
# ``plant`` fields are discovered below; these paths cover the operational
# records whose plant lives on a delivery line or finished delivery.
PLANT_RELATION_PATHS = {
    "DeliveryDump": ("lines__plant",),
    "OutboundSession": ("dump__lines__plant",),
    "OutboundScan": ("line__plant",),
    "CompletedOutboundDelivery": ("session__dump__lines__plant",),
    "FinishedDelivery": ("plant", "session__dump__lines__plant"),
    "DispatchedSerial": ("finished_delivery__plant",),
    "ScanLog": ("session__dump__lines__plant",),
}


def _plant_paths(model) -> list[str]:
    """Return query paths containing a model's physical plant code."""
    paths = list(PLANT_RELATION_PATHS.get(model.__name__, ()))
    for field in model._meta.concrete_fields:
        if field.name not in {"plant", "system_plant", "source_plant", "receiving_plant", "plant_code"}:
            continue
        if field.is_relation:
            paths.append(f"{field.name}__plant_code")
        else:
            paths.append(field.name)
    return list(dict.fromkeys(paths))


def registered_modules() -> list[tuple[str, list[Any]]]:
    """Return every concrete Meril-V model exactly once, grouped for the UI."""
    models_by_name = {
        model.__name__: model
        for model in apps.get_app_config("merilv").get_models()
        if not model._meta.proxy and not model._meta.abstract and not model._meta.auto_created
    }
    result = []
    used: set[str] = set()
    for label, names in MODULES.items():
        if label in EXCLUDED_MODULES:
            used.update(names)
            continue
        models = [models_by_name[name] for name in names if name in models_by_name and name not in used]
        used.update(model.__name__ for model in models)
        if models:
            result.append((label, models))
    extras = [model for name, model in models_by_name.items() if name not in used]
    if extras:
        result.append(("Other Meril-V tables", sorted(extras, key=lambda model: model.__name__.lower())))
    return result


def module_choices() -> list[tuple[str, str]]:
    return [(label, label) for label, _models in registered_modules()]


class FullExportForm(forms.Form):
    modules = forms.MultipleChoiceField(
        choices=(), widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Select at least one Meril-V module."},
    )
    entity = forms.ModelChoiceField(queryset=Entity.objects.none(), required=False, empty_label="All entities")
    plant = forms.ModelChoiceField(queryset=PlantMaster.objects.none(), required=False, empty_label="All permitted plants")
    user = forms.ModelChoiceField(
        queryset=get_user_model()._default_manager.none(), required=False, empty_label="All users",
    )
    date_from = forms.DateField(
        required=True,
        label="From date",
        widget=forms.DateInput(attrs={"type": "date"}),
        error_messages={"required": "Select a start date."},
    )
    date_to = forms.DateField(
        required=True,
        label="To date",
        widget=forms.DateInput(attrs={"type": "date"}),
        error_messages={"required": "Select an end date."},
    )
    delivery_no = forms.CharField(required=False, max_length=80, label="Delivery number", strip=True)
    include_files = forms.BooleanField(required=False, initial=True, label="Include uploaded source files")

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop("actor", None)
        super().__init__(*args, **kwargs)
        choices = module_choices()
        self.fields["modules"].choices = choices
        self.fields["modules"].initial = [value for value, _label in choices]
        entities = Entity.objects.order_by("sort_order", "code")
        allowed_entities = entity_scope(actor) if actor is not None else None
        if allowed_entities is not None:
            entities = entities.filter(code__in=allowed_entities)
        self.fields["entity"].queryset = entities
        plants = PlantMaster.objects.order_by("plant_code")
        allowed_plants = plant_scope(actor) if actor is not None else set()
        if allowed_plants is not None:
            plants = plants.filter(plant_code__in=allowed_plants)
        self.fields["plant"].queryset = plants
        users = get_user_model()._default_manager.order_by("username", "pk")
        if not getattr(actor, "is_superuser", False):
            users = users.filter(is_superuser=False)
            team = team_scope(actor)
            if team is not None:
                users = users.filter(pk__in=team)
        self.fields["user"].queryset = users
        self.fields["entity"].widget.attrs["class"] = "mv-select"
        self.fields["plant"].widget.attrs["class"] = "mv-select"
        self.fields["user"].widget.attrs["class"] = "mv-select"
        self.fields["date_from"].widget.attrs["class"] = "mv-input"
        self.fields["date_to"].widget.attrs["class"] = "mv-input"
        self.fields["delivery_no"].widget.attrs.update({"class": "mv-input", "placeholder": "Exact or partial delivery number"})
        self.fields["include_files"].widget.attrs["class"] = "mv-chk"

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("date_from"), cleaned.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "The end date must be on or after the start date.")
        return cleaned


def _relation_paths(model, target_model, max_depth: int = 3) -> list[str]:
    """All forward FK / one-to-one paths from a model to ``target_model``."""
    paths: list[str] = []

    def walk(current, prefix: str, seen: frozenset[type], depth: int) -> None:
        if depth >= max_depth:
            return
        for field in current._meta.get_fields():
            if not field.concrete or not field.is_relation or not (field.many_to_one or field.one_to_one):
                continue
            related = field.related_model
            path = f"{prefix}__{field.name}" if prefix else field.name
            if related is target_model:
                paths.append(path)
            elif related not in seen:
                walk(related, path, seen | {related}, depth + 1)

    walk(model, "", frozenset({model}), 0)
    return list(dict.fromkeys(paths))


def _named_field_paths(model, names: tuple[str, ...], max_depth: int = 3):
    """Paths to named date or delivery fields through forward relations."""
    found = []

    def walk(current, prefix: str, seen: frozenset[type], depth: int) -> None:
        fields = {field.name: field for field in current._meta.concrete_fields}
        for name in names:
            field = fields.get(name)
            if field is None:
                continue
            if name in DATE_FIELD_NAMES and not isinstance(field, (DateField, DateTimeField)):
                continue
            path = f"{prefix}__{name}" if prefix else name
            found.append((path, field))
        if depth >= max_depth:
            return
        for field in current._meta.get_fields():
            if not field.concrete or not field.is_relation or not (field.many_to_one or field.one_to_one):
                continue
            related = field.related_model
            if related in seen:
                continue
            path = f"{prefix}__{field.name}" if prefix else field.name
            walk(related, path, seen | {related}, depth + 1)

    walk(model, "", frozenset({model}), 0)
    return list(dict.fromkeys(found))


def _or_q(paths: list[str], lookup: str, value) -> Q:
    query = Q()
    for path in paths:
        query |= Q(**{f"{path}__{lookup}": value})
    return query


def _apply_filters(model, queryset, filters: dict[str, Any]):
    coverage = {"entity": "not selected", "user": "not selected", "plant": "not selected", "date": "not selected", "delivery": "not selected"}
    allowed_plants = filters.get("_allowed_plants")
    plant_paths = _plant_paths(model)
    if allowed_plants is not None:
        if plant_paths:
            queryset = queryset.filter(_or_q(plant_paths, "in", allowed_plants)).distinct()
            coverage["plant"] = "restricted to assigned plants"
        else:
            # A manager must not receive unscoped audit/master rows merely
            # because that model has no physical plant column.
            queryset = queryset.none()
            coverage["plant"] = "no plant relation — excluded for scoped user"

    # Entity boundary applies whether or not an entity was selected in the UI.
    # This is an access rule, not merely an optional report filter.
    allowed_entities = filters.get("_allowed_entities")
    if allowed_entities is not None:
        paths = ["code"] if model is Entity else [
            path + "__code" for path in _relation_paths(model, Entity)
        ]
        if paths:
            queryset = queryset.filter(_or_q(paths, "in", allowed_entities)).distinct()
            coverage["entity"] = "restricted to assigned entities"
        else:
            queryset = queryset.none()
            coverage["entity"] = "no entity relation — excluded for scoped user"

    # Keep row level activity inside the user's permitted team. Models without
    # a user FK cannot reveal individual team activity and are excluded for a
    # scoped user rather than accidentally exporting everyone's rows.
    allowed_users = filters.get("_allowed_users")
    if allowed_users is not None:
        paths = _relation_paths(model, get_user_model())
        if paths:
            queryset = queryset.filter(_or_q(paths, "in", allowed_users)).distinct()
            coverage["user"] = "restricted to permitted team"
        else:
            queryset = queryset.none()
            coverage["user"] = "no user relation — excluded for scoped user"

    plant = filters.get("plant")
    if plant:
        if plant_paths:
            queryset = queryset.filter(_or_q(plant_paths, "exact", plant.plant_code)).distinct()
            coverage["plant"] = "applied"
        else:
            queryset = queryset.none()
            coverage["plant"] = "not applicable — no plant relation"
    entity = filters.get("entity")
    if entity:
        paths = ["pk"] if model is Entity else _relation_paths(model, Entity)
        if paths:
            queryset = queryset.filter(_or_q(paths, "exact", entity.pk)).distinct()
            coverage["entity"] = "applied"
        else:
            coverage["entity"] = "not applicable"

    user = filters.get("user")
    if user:
        paths = _relation_paths(model, get_user_model())
        if paths:
            queryset = queryset.filter(_or_q(paths, "exact", user.pk)).distinct()
            coverage["user"] = "applied"
        else:
            coverage["user"] = "not applicable — no user relation on this table"

    start, end = filters.get("date_from"), filters.get("date_to")
    if start or end:
        paths = _named_field_paths(model, DATE_FIELD_NAMES)
        if paths:
            date_query = Q()
            for path, field in paths:
                lookup_path = f"{path}__date" if isinstance(field, DateTimeField) else path
                field_query = Q()
                if start:
                    field_query &= Q(**{f"{lookup_path}__gte": start})
                if end:
                    field_query &= Q(**{f"{lookup_path}__lte": end})
                date_query |= field_query
            queryset = queryset.filter(date_query).distinct()
            coverage["date"] = "applied to available timestamps"
        else:
            coverage["date"] = "not applicable — no timestamp on this table"

    delivery = (filters.get("delivery_no") or "").strip()
    if delivery:
        paths = [path for path, _field in _named_field_paths(model, ("delivery_no",))]
        paths.extend(REVERSE_DELIVERY_PATHS.get(model.__name__, ()))
        if paths:
            queryset = queryset.filter(_or_q(list(dict.fromkeys(paths)), "icontains", delivery)).distinct()
            coverage["delivery"] = "applied"
        else:
            coverage["delivery"] = "not applicable — no delivery reference on this table"
    return queryset, coverage


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bytes):
        import base64
        return base64.b64encode(value).decode("ascii")
    return str(value)


def _human_readable_value(value: Any) -> str:
    """Render structured JSON as plain key/value text suitable for Excel users."""
    if isinstance(value, str):
        candidate = value.strip()
        if candidate.startswith(("{", "[")):
            try:
                decoded = json.loads(candidate)
            except (TypeError, ValueError):
                try:
                    decoded = ast.literal_eval(candidate)
                except (ValueError, SyntaxError):
                    decoded = None
            if isinstance(decoded, (dict, list, tuple)):
                return _human_readable_value(decoded)
        elif candidate.startswith("(") and ("'" in candidate or '"' in candidate):
            try:
                decoded = ast.literal_eval(candidate)
            except (ValueError, SyntaxError):
                decoded = None
            if isinstance(decoded, (dict, list, tuple)):
                return _human_readable_value(decoded)
        return value
    if isinstance(value, dict):
        if not value:
            return "No data"
        return "; ".join(
            f"{key}: {_human_readable_value(item)}" for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        if not value:
            return "None"
        if all(not isinstance(item, (dict, list, tuple)) for item in value):
            return "; ".join(_human_readable_value(item) for item in value)
        return " | ".join(
            f"Item {index}: {_human_readable_value(item)}"
            for index, item in enumerate(value, start=1)
        )
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _safe_archive_part(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value or "file").strip("._")
    return cleaned or "file"


def _csv_writer(archive: zipfile.ZipFile, filename: str):
    raw = archive.open(filename, "w", force_zip64=True)
    text = TextIOWrapper(raw, encoding="utf-8-sig", newline="")
    return csv.writer(text), text


def _close_csv(text: TextIOWrapper) -> None:
    """Flush and close a ZIP member before opening the next one."""
    text.flush()
    text.close()


def _actor_paths(model) -> list[str]:
    return _relation_paths(model, get_user_model())


def _write_user_activity(archive, selected_models, filters, user_cache):
    """Write one row per model, actor role and user for the selected data."""
    writer, text = _csv_writer(archive, "summaries/user_activity_by_table.csv")
    writer.writerow(["user_id", "username", "email", "module", "table", "actor_field", "records"])
    for module, model in selected_models:
        queryset, _coverage = _apply_filters(model, model._default_manager.all(), filters)
        for actor_path in _actor_paths(model):
            actor_queryset = queryset
            if filters.get("user"):
                actor_queryset = actor_queryset.filter(**{actor_path: filters["user"].pk})
            elif filters.get("_allowed_users") is not None:
                actor_queryset = actor_queryset.filter(**{f"{actor_path}__in": filters["_allowed_users"]})
            rows = (
                actor_queryset.exclude(**{f"{actor_path}__isnull": True})
                .values(actor_path)
                .annotate(record_count=Count("pk"))
                .order_by(actor_path)
            )
            for row in rows.iterator(chunk_size=2000):
                user_id = row[actor_path]
                person = user_cache.get(user_id, (str(user_id), ""))
                writer.writerow([
                    user_id, person[0], person[1], module,
                    model.__name__, actor_path, row["record_count"],
                ])
    _close_csv(text)


def _write_user_roster(archive, filters):
    """Include identity and Meril-V role membership without password hashes."""
    user_model = get_user_model()
    queryset = user_model._default_manager.all().prefetch_related(
        "groups__permissions__content_type", "user_permissions__content_type",
    )
    selected_user = filters.get("user")
    if selected_user:
        queryset = queryset.filter(pk=selected_user.pk)
    writer, text = _csv_writer(archive, "summaries/users_and_roles.csv")
    writer.writerow([
        "user_id", "username", "first_name", "last_name", "email", "is_active",
        "is_staff", "is_superuser", "date_joined", "last_login",
        "groups", "merilv_permissions",
    ])
    for user in queryset.iterator(chunk_size=1000):
        groups = sorted(user.groups.all(), key=lambda group: group.name.casefold())
        permission_names = set()
        direct_permissions = user.user_permissions.all()
        for permission in direct_permissions:
            permission_names.add(f"{permission.content_type.app_label}.{permission.codename}")
        for group in groups:
            for permission in group.permissions.all():
                if permission.content_type.app_label == "merilv":
                    permission_names.add(f"{permission.content_type.app_label}.{permission.codename}")
        writer.writerow([
            user.pk, user.get_username(), user.first_name, user.last_name, user.email,
            user.is_active, user.is_staff, user.is_superuser,
            _csv_cell(user.date_joined), _csv_cell(user.last_login),
            json.dumps([group.name for group in groups], ensure_ascii=False),
            json.dumps(sorted(permission_names), ensure_ascii=False),
        ])
    _close_csv(text)


USER_TOTALS = {
    ("OutboundScan", "scanned_by"): "outbound_scans_accepted",
    ("FinishedDelivery", "picker"): "deliveries_finished",
    ("CompletedOutboundDelivery", "completed_by"): "delivery_picks_completed",
    ("OutboundSession", "operator"): "outbound_sessions_opened",
    ("ValidationRun", "created_by"): "validation_runs_created",
    ("ScanSession", "created_by"): "extractor_sessions_opened",
    ("ScanRecord", "session__created_by"): "extractor_records_in_user_sessions",
    ("BranchTransferPlan", "created_by"): "branch_transfer_plans_created",
    ("BranchTransferReceipt", "received_by"): "branch_transfer_receipts_received",
    ("BranchTransferReceiptScan", "scanned_by"): "branch_transfer_receipt_scans",
    ("BtScanSession", "created_by"): "bt_scan_sessions_opened",
    ("BtScan", "scanned_by"): "bt_scans_accepted",
    ("Zva05Dump", "created_by"): "zva05_dumps_opened",
    ("Zva05Scan", "scanned_by"): "zva05_scans_accepted",
    ("ConsolidationRun", "created_by"): "consolidation_runs_created",
    ("ActivityLog", "actor"): "activity_log_entries",
}


def _user_role(user) -> str:
    """Return the highest Meril-V role held by a scanner."""
    if not user:
        return "Unassigned"
    names = set(user.groups.values_list("name", flat=True))
    for role in ("Meril-V Admin", "Global SCM", "Meril-V Manager", "Warehouse Manager",
                 "Meril-V Picker", "Meril-V User", "Warehouse Picker", "Meril-V Viewer"):
        if role in names:
            return role
    return "No Meril-V role"


def _duration(session) -> str:
    if not session or not session.created_at:
        return ""
    end = session.updated_at or timezone.now()
    seconds = max(0, int((end - session.created_at).total_seconds()))
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _add_delivery_progress_sheets(workbook, sheet_name, filters, protected_user_ids):
    """Add a delivery/session rollup and a row per scanned or pending unit."""
    from .models import (
        CompletedOutboundDelivery, DeliveryLine, FinishedDelivery,
        OutboundScan, OutboundSession,
    )

    progress = workbook.create_sheet(sheet_name("Delivery progress"))
    _styled_append(progress, [
        "Entity", "Plant", "Delivery number", "Delivery date", "Item", "Material", "Batch", "Session ID",
        "Session name", "Session status", "Session created at", "Session duration", "Operator", "Operator role", "Pick status",
        "Finished delivery status", "Required qty", "Scanned qty", "Pending qty",
        "Scanned serial count", "Pending serials known in source?",
    ], header=True)
    serial_sheet = workbook.create_sheet(sheet_name("Delivery serials pending"))
    _styled_append(serial_sheet, [
        "Entity", "Plant", "Delivery number", "Delivery date", "Session ID", "Session status", "Item", "Material", "Batch",
        "Serial identity", "Serial only", "Scan status", "Scanned by", "Scanner role", "Scanned at",
        "Required qty", "Scanned qty", "Pending qty", "Detail",
    ], header=True)
    user_delivery = workbook.create_sheet(sheet_name("User delivery scan summary"))
    _styled_append(user_delivery, [
        "Entity", "Plant", "Delivery number", "Delivery date", "Session ID", "Session name", "Session status",
        "Session created at", "Session duration", "User ID", "Person name", "User role", "User scans", "User distinct serials",
        "Required qty", "Delivery scanned qty", "Delivery pending qty (shared)",
        "Pick status", "Delivery finished status",
    ], header=True)
    delivery_status: dict[tuple[int, str], dict[str, Any]] = {}
    sessions_by_id: dict[int, Any] = {}
    role_cache: dict[int, str] = {}
    name_cache = {
        row["pk"]: (f"{row['first_name']} {row['last_name']}".strip() or row["username"])
        for row in get_user_model().objects.values("pk", "username", "first_name", "last_name")
    }

    def name_for(user_id, username=""):
        return name_cache.get(user_id, username or "Unassigned")

    def role_for(user_id, user=None):
        if not user_id:
            return "Unassigned"
        if user_id not in role_cache:
            if user is None:
                user = get_user_model().objects.filter(pk=user_id).first()
            role_cache[user_id] = _user_role(user)
        return role_cache[user_id]

    def write_line(entity_code, line, session, scans, pick_done, finished_status):
        scan_count = len(scans)
        required = line.required_qty or Decimal("0")
        pending = max(required - Decimal(scan_count), Decimal("0"))
        session_id = session.pk if session else ""
        session_status = session.get_status_display() if session else "Not started"
        session_name = (session.name or f"Session #{session.pk}") if session else ""
        operator = name_for(session.operator_id, session.operator.get_username()) if session and session.operator else ""
        if session and session.operator_id in protected_user_ids:
            operator = "Protected account"
        pick_status = "Completed" if pick_done else ("Pending" if session else "Not started")
        serials_known = "No — source delivery lines contain quantities, not expected serial IDs"
        _styled_append(progress, [
            entity_code, line.plant, line.delivery_no, line.delivery_date, line.item_no, line.material, line.batch,
            session_id, session_name, session_status,
            session.created_at if session else "", _duration(session), operator,
            role_for(session.operator_id, session.operator) if session and session.operator_id else "", pick_status,
            finished_status, format(required, "f"), scan_count, format(pending, "f"),
            scan_count, serials_known,
        ])
        for scan in scans:
            _styled_append(serial_sheet, [
                entity_code, line.plant, line.delivery_no, line.delivery_date, session_id, session_status, line.item_no,
                line.material, line.batch, scan.serial_identity, scan.serial_only,
                "Scanned",
                "Protected account" if scan.scanned_by_id in protected_user_ids else (
                    name_for(scan.scanned_by_id, scan.scanned_by.get_username()) if scan.scanned_by else ""
                ),
                "Protected account" if scan.scanned_by_id in protected_user_ids else role_for(scan.scanned_by_id, scan.scanned_by),
                scan.created_at, format(required, "f"), scan_count,
                format(pending, "f"), "Accepted serial scan",
            ])
        if pending > 0:
            _styled_append(serial_sheet, [
                entity_code, line.plant, line.delivery_no, line.delivery_date, session_id, session_status, line.item_no,
                line.material, line.batch, "", "", "Pending", "", "",
                "", format(required, "f"), scan_count, format(pending, "f"),
                "Pending quantity; expected serial IDs are not stored on the source delivery line",
            ])

    # Lines are emitted per actual session, so retries/sessions remain distinguishable.
    # A session is visible when the permitted user operated it OR performed
    # activity in it.  This matters for a picker scanning a manager-created
    # session: the picker must see their own work, but never a sibling's.
    allowed_users = filters.get("_allowed_users")
    session_filters = {**filters, "user": None, "_allowed_users": None}
    sessions, _ = _apply_filters(
        OutboundSession,
        OutboundSession.objects.select_related("entity", "dump", "operator"), session_filters,
    )
    if allowed_users is not None:
        sessions = sessions.filter(
            Q(operator_id__in=allowed_users)
            | Q(scans__scanned_by_id__in=allowed_users)
            | Q(completed_deliveries__completed_by_id__in=allowed_users)
            | Q(finished__picker_id__in=allowed_users)
        ).distinct()
    if filters.get("user"):
        scan_session_ids = OutboundScan.objects.filter(
            scanned_by=filters["user"],
        ).values_list("session_id", flat=True)
        completion_session_ids = CompletedOutboundDelivery.objects.filter(
            completed_by=filters["user"],
        ).values_list("session_id", flat=True)
        sessions = sessions.filter(
            Q(operator=filters["user"])
            | Q(pk__in=scan_session_ids)
            | Q(pk__in=completion_session_ids)
        )
    for session in sessions.iterator(chunk_size=300):
        sessions_by_id[session.pk] = session
        if not session.dump_id:
            continue
        line_filters = {**filters, "_allowed_users": None}
        lines, _ = _apply_filters(
            DeliveryLine,
            DeliveryLine.objects.filter(dump_id=session.dump_id).select_related("entity"), line_filters,
        )
        scans_by_line: dict[int, list[Any]] = {}
        scans = (
            OutboundScan.objects.filter(session=session, line__in=lines)
            .select_related("line", "scanned_by").order_by("created_at", "pk")
        )
        if allowed_users is not None:
            scans = scans.filter(scanned_by_id__in=allowed_users)
        for scan in scans.iterator(chunk_size=1500):
            if scan.line_id:
                scans_by_line.setdefault(scan.line_id, []).append(scan)
        completion_rows = CompletedOutboundDelivery.objects.filter(session=session)
        if allowed_users is not None:
            completion_rows = completion_rows.filter(completed_by_id__in=allowed_users)
        completed = set(completion_rows.values_list("delivery_no", flat=True))
        finished_rows = FinishedDelivery.objects.filter(session=session)
        if allowed_users is not None:
            finished_rows = finished_rows.filter(picker_id__in=allowed_users)
        finished = {
            row.delivery_no: row.get_status_display()
            for row in finished_rows
        }
        delivery_totals: dict[str, list[Any]] = {}
        for line in lines.iterator(chunk_size=1500):
            values = delivery_totals.setdefault(line.delivery_no, [Decimal("0"), 0])
            values[0] += line.required_qty or Decimal("0")
            values[1] += len(scans_by_line.get(line.pk, []))
        for delivery_no, (required, scanned) in delivery_totals.items():
            delivery_status[(session.pk, delivery_no)] = {
                "required": required,
                "scanned": scanned,
                "pending": max(required - Decimal(scanned), Decimal("0")),
                "pick_status": "Completed" if delivery_no in completed else "Pending",
                "finished_status": finished.get(delivery_no, "Not finished"),
            }
        for line in lines.iterator(chunk_size=1500):
            write_line(
                session.entity.code, line, session, scans_by_line.get(line.pk, []),
                line.delivery_no in completed,
                finished.get(line.delivery_no, "Not finished"),
            )

    # Delivery lines in dumps never opened in an outbound session are explicitly pending.
    if not filters.get("user") and not (allowed_users is not None and len(allowed_users) == 1):
        unstarted, _ = _apply_filters(
            DeliveryLine,
            DeliveryLine.objects.filter(dump__sessions__isnull=True).select_related("entity"),
            {**filters, "_allowed_users": None},
        )
        for line in unstarted.iterator(chunk_size=1500):
            write_line(line.entity.code, line, None, [], False, "Not finished")

    # Directly answer who scanned which delivery and how many accepted scans
    # they recorded. The serial worksheet above remains the row-level detail.
    scan_queryset = OutboundScan.objects.select_related(
        "session", "session__entity", "scanned_by", "line",
    )
    scan_queryset, _ = _apply_filters(OutboundScan, scan_queryset, filters)
    if filters.get("user"):
        scan_queryset = scan_queryset.filter(scanned_by_id=filters["user"].pk)
    grouped = (
        scan_queryset.values(
            "session__entity__code", "line__plant", "line__delivery_no", "line__delivery_date",
            "session_id", "session__name", "session__status", "session__created_at",
            "session__updated_at", "scanned_by_id", "scanned_by__username",
        )
        .annotate(scan_count=Count("pk"), serial_count=Count("serial_identity", distinct=True))
        .order_by("session__entity__code", "line__delivery_no", "session_id", "scanned_by__username")
    )
    users_with_scans: set[tuple[int, str, int | None]] = set()
    for row in grouped.iterator(chunk_size=1500):
        session_name = row["session__name"] or f"Session #{row['session_id']}"
        delivery_no = row["line__delivery_no"] or ""
        status = delivery_status.get((row["session_id"], delivery_no), {})
        users_with_scans.add((row["session_id"], delivery_no, row["scanned_by_id"]))
        _styled_append(user_delivery, [
            row["session__entity__code"], row["line__plant"] or "", delivery_no or "Unassigned delivery",
            row["line__delivery_date"], row["session_id"], session_name, row["session__status"],
            row["session__created_at"], _duration(type("SessionRow", (), {
                "created_at": row["session__created_at"], "updated_at": row["session__updated_at"]
            })()),
            "" if row["scanned_by_id"] in protected_user_ids else row["scanned_by_id"],
            "Protected account" if row["scanned_by_id"] in protected_user_ids else name_for(row["scanned_by_id"], row["scanned_by__username"]),
            "Protected account" if row["scanned_by_id"] in protected_user_ids else role_for(row["scanned_by_id"]),
            row["scan_count"], row["serial_count"],
            format(status.get("required", Decimal("0")), "f"),
            status.get("scanned", 0), format(status.get("pending", Decimal("0")), "f"),
            status.get("pick_status", "Pending"), status.get("finished_status", "Not finished"),
        ])

    completions, _ = _apply_filters(
        CompletedOutboundDelivery,
        CompletedOutboundDelivery.objects.select_related("session", "completed_by"), filters,
    )
    if filters.get("user"):
        completions = completions.filter(completed_by_id=filters["user"].pk)
    for completion in completions.iterator(chunk_size=1000):
        actor_id = completion.completed_by_id
        if not actor_id or (completion.session_id, completion.delivery_no, actor_id) in users_with_scans:
            continue
        status = delivery_status.get((completion.session_id, completion.delivery_no), {})
        session = completion.session
        line = DeliveryLine.objects.filter(dump_id=session.dump_id, delivery_no=completion.delivery_no).first()
        hidden = actor_id in protected_user_ids
        _styled_append(user_delivery, [
            session.entity.code, line.plant if line else "", completion.delivery_no, line.delivery_date if line else "", session.pk,
            session.name or f"Session #{session.pk}", session.get_status_display(),
            session.created_at, _duration(session), "" if hidden else actor_id,
            "Protected account" if hidden else name_for(actor_id, completion.completed_by.get_username()),
            "Protected account" if hidden else role_for(actor_id, completion.completed_by), 0, 0,
            format(status.get("required", Decimal("0")), "f"),
            status.get("scanned", 0), format(status.get("pending", Decimal("0")), "f"),
            "Completed", status.get("finished_status", "Not finished"),
        ])
        users_with_scans.add((completion.session_id, completion.delivery_no, actor_id))

    # The session operator provides context for each delivery even when they
    # have no direct scan or completion event attributed to them.
    for (session_id, delivery_no), status in delivery_status.items():
        session = sessions_by_id.get(session_id)
        if not session or not session.operator_id:
            continue
        if filters.get("user") and session.operator_id != filters["user"].pk:
            continue
        operator_id = session.operator_id
        if (session_id, delivery_no, operator_id) in users_with_scans:
            continue
        hidden = operator_id in protected_user_ids
        line = DeliveryLine.objects.filter(dump_id=session.dump_id, delivery_no=delivery_no).first()
        _styled_append(user_delivery, [
            session.entity.code, line.plant if line else "", delivery_no, line.delivery_date if line else "", session.pk,
            session.name or f"Session #{session.pk}", session.get_status_display(),
            session.created_at, _duration(session), "" if hidden else (operator_id or ""),
            "Protected account" if hidden else name_for(operator_id, session.operator.get_username() if session.operator else "Unassigned"),
            "Protected account" if hidden else role_for(operator_id, session.operator), 0, 0,
            format(status["required"], "f"), status["scanned"],
            format(status["pending"], "f"), status["pick_status"], status["finished_status"],
        ])


def _add_outbound_session_sheet(workbook, sheet_name, filters, protected_user_ids):
    """Write the complete outbound view to one structured worksheet."""
    from .models import CompletedOutboundDelivery, DeliveryLine, FinishedDelivery, OutboundScan, OutboundSession

    sheet = workbook.create_sheet(sheet_name("Outbound session report"))
    _styled_append(sheet, [
        "Plant ID", "Dump name", "Active session ID", "Session name", "Session status",
        "Session started by", "Session active at", "Session last activity",
        "Delivery number", "Customer", "Delivery date", "Delivery status",
        "Delivery completed by", "Delivery completed at", "Finished by", "Finished at",
        "Total required qty", "Total scanned qty", "Pending qty", "Completion %",
        "Total serials scanned", "Session duration",
    ], header=True)

    user_model = get_user_model()
    users = {
        row["pk"]: (f"{row['first_name']} {row['last_name']}".strip() or row["username"])
        for row in user_model.objects.values("pk", "username", "first_name", "last_name")
    }

    def person(user_id):
        if not user_id:
            return ""
        if user_id in protected_user_ids:
            return "Protected account"
        return users.get(user_id, "Unassigned")

    def emit(session, dump, entity_code, delivery_no, lines, scans, completion, finished):
        required = sum((line.required_qty or Decimal("0") for line in lines), Decimal("0"))
        scanned = len({scan.serial_identity for scan in scans})
        pending = max(required - Decimal(scanned), Decimal("0"))
        completion_pct = round((Decimal(scanned) / required) * 100, 2) if required else Decimal("0")
        plant = next((line.plant for line in lines if line.plant), "")
        first_line = lines[0] if lines else None
        completed = completion is not None
        _styled_append(sheet, [
            plant, dump.original_filename if dump else "", session.pk if session else "",
            session.name if session else "", session.get_status_display() if session else "No active session",
            person(session.operator_id) if session else "", session.created_at if session else "",
            session.updated_at if session else "", delivery_no, first_line.customer_name if first_line else "",
            first_line.delivery_date if first_line else "",
            "Completed" if completed else "Pending",
            person(completion.completed_by_id) if completion else "",
            completion.completed_at if completion else "",
            person(finished.picker_id) if finished else "",
            finished.created_at if finished else "",
            format(required, "f"), scanned, format(pending, "f"), float(completion_pct),
            scanned, _duration(session) if session else "",
        ])

    allowed_users = filters.get("_allowed_users")
    session_filters = {**filters, "_allowed_users": None}
    sessions, _ = _apply_filters(
        OutboundSession,
        OutboundSession.objects.select_related("entity", "dump", "operator"),
        session_filters,
    )
    if allowed_users is not None:
        sessions = sessions.filter(
            Q(operator_id__in=allowed_users)
            | Q(scans__scanned_by_id__in=allowed_users)
            | Q(completed_deliveries__completed_by_id__in=allowed_users)
            | Q(finished__picker_id__in=allowed_users)
        ).distinct()
    for session in sessions.iterator(chunk_size=300):
        if not session.dump_id:
            continue
        lines, _ = _apply_filters(
            DeliveryLine,
            DeliveryLine.objects.filter(dump_id=session.dump_id),
            {**filters, "_allowed_users": None},
        )
        lines = list(lines)
        by_delivery: dict[str, list[Any]] = {}
        for line in lines:
            by_delivery.setdefault(line.delivery_no, []).append(line)
        scans = OutboundScan.objects.filter(session=session, line__in=lines).select_related("scanned_by")
        if allowed_users is not None:
            scans = scans.filter(scanned_by_id__in=allowed_users)
        scans_by_delivery: dict[str, list[Any]] = {}
        for scan in scans.iterator(chunk_size=2000):
            if scan.line_id:
                scans_by_delivery.setdefault(scan.line.delivery_no, []).append(scan)
        completion_rows = CompletedOutboundDelivery.objects.filter(session=session)
        finished_rows = FinishedDelivery.objects.filter(session=session)
        if allowed_users is not None:
            completion_rows = completion_rows.filter(completed_by_id__in=allowed_users)
            finished_rows = finished_rows.filter(picker_id__in=allowed_users)
        completions = {
            row.delivery_no: row
            for row in completion_rows.select_related("completed_by")
        }
        finished = {
            row.delivery_no: row
            for row in finished_rows.select_related("picker")
        }
        for delivery_no, delivery_lines in by_delivery.items():
            emit(session, session.dump, session.entity.code, delivery_no, delivery_lines,
                 scans_by_delivery.get(delivery_no, []), completions.get(delivery_no),
                 finished.get(delivery_no))

    # Include deliveries from dumps that have not been opened in a session yet.
    if allowed_users is None or len(allowed_users) != 1:
        unstarted, _ = _apply_filters(
            DeliveryLine,
            DeliveryLine.objects.filter(dump__sessions__isnull=True).select_related("dump"),
            {**filters, "_allowed_users": None},
        )
    else:
        unstarted = DeliveryLine.objects.none()
    by_dump_delivery: dict[tuple[int, str], list[Any]] = {}
    for line in unstarted.iterator(chunk_size=2000):
        by_dump_delivery.setdefault((line.dump_id, line.delivery_no), []).append(line)
    for (dump_id, delivery_no), lines in by_dump_delivery.items():
        dump = lines[0].dump
        emit(None, dump, dump.entity.code, delivery_no, lines, [], None, None)


def _write_user_totals(archive, selected_models, filters):
    """Pivot the key scan and delivery counts into one row per user."""
    user_model = get_user_model()
    users = user_model._default_manager.all()
    if filters.get("user"):
        users = users.filter(pk=filters["user"].pk)
    elif filters.get("_allowed_users") is not None:
        users = users.filter(pk__in=filters["_allowed_users"])
    rows_by_user = {
        user.pk: {
            "user_id": user.pk,
            "username": user.get_username(),
            "email": user.email,
            **{metric: 0 for metric in USER_TOTALS.values()},
        }
        for user in users.only("pk", "username", "email")
    }
    by_name = {model.__name__: (module, model) for module, model in selected_models}
    for (model_name, actor_path), metric in USER_TOTALS.items():
        if model_name not in by_name:
            continue
        _module, model = by_name[model_name]
        queryset, _coverage = _apply_filters(model, model._default_manager.all(), filters)
        if actor_path not in _actor_paths(model):
            continue
        if not filters.get("user") and filters.get("_allowed_users") is not None:
            queryset = queryset.filter(**{f"{actor_path}__in": filters["_allowed_users"]})
        counts = (
            queryset.exclude(**{f"{actor_path}__isnull": True})
            .values(actor_path)
            .annotate(record_count=Count("pk"))
        )
        for result in counts.iterator(chunk_size=2000):
            user_id = result[actor_path]
            if user_id in rows_by_user:
                rows_by_user[user_id][metric] = result["record_count"]

    writer, text = _csv_writer(archive, "summaries/user_scan_delivery_totals.csv")
    headers = ["user_id", "username", "email", *USER_TOTALS.values()]
    writer.writerow(headers)
    for user_id in sorted(rows_by_user):
        writer.writerow([rows_by_user[user_id][header] for header in headers])
    _close_csv(text)


def build_archive(filters: dict[str, Any], generated_by) -> tempfile.SpooledTemporaryFile:
    """Create the complete ZIP export in a disk-backed temporary stream."""
    selected = set(filters["modules"])
    available = dict(registered_modules())
    selected_models = [
        (module, model)
        for module in available
        if module in selected
        for model in available[module]
    ]
    selected_models.sort(key=lambda pair: (pair[0].casefold(), pair[1]._meta.label_lower))
    output = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024, mode="w+b")
    manifest = []
    file_manifest = []
    user_model = get_user_model()
    user_cache = {
        row["pk"]: (row["username"], row["email"])
        for row in user_model._default_manager.values("pk", "username", "email")
    }
    include_files = bool(filters.get("include_files"))

    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for module, model in selected_models:
            queryset, coverage = _apply_filters(model, model._default_manager.all(), filters)
            row_count = queryset.count()
            file_fields = [
                field for field in model._meta.concrete_fields
                if isinstance(field, (DjangoFileField, DjangoImageField))
            ]
            headers = [field.attname for field in model._meta.concrete_fields]
            if include_files:
                headers += [f"archive_path::{field.name}" for field in file_fields]
            archive_name = f"tables/{slugify(module)}/{model._meta.model_name}.csv"
            writer, text = _csv_writer(archive, archive_name)
            pending_files = []
            writer.writerow(headers)
            for obj in queryset.iterator(chunk_size=2000):
                values = [_csv_cell(getattr(obj, field.attname)) for field in model._meta.concrete_fields]
                paths = []
                if include_files:
                    for field in file_fields:
                        stored = getattr(obj, field.name)
                        original_name = stored.name if stored else ""
                        archive_path = ""
                        state = "empty"
                        if original_name:
                            basename = PurePosixPath(original_name.replace("\\", "/")).name
                            archive_path = (
                                f"source_files/{_safe_archive_part(model._meta.model_name)}/"
                                f"{_safe_archive_part(str(obj.pk))}/"
                                f"{_safe_archive_part(field.name)}__{_safe_archive_part(basename)}"
                            )
                            pending_files.append((field, obj.pk, field.name, original_name, archive_path))
                        paths.append(archive_path)
                writer.writerow(values + paths)
            _close_csv(text)
            # ZIP supports only one open writer at a time. Copy source uploads
            # after closing the table CSV, retaining the path in its row.
            for field, object_pk, field_name, original_name, archive_path in pending_files:
                try:
                    with field.storage.open(original_name, "rb") as source:
                        with archive.open(archive_path, "w", force_zip64=True) as target:
                            shutil.copyfileobj(source, target, length=1024 * 1024)
                    state = "copied"
                except Exception as exc:  # noqa: BLE001 — storage backends expose different read errors
                    state = f"missing/unreadable: {type(exc).__name__}"
                    archive_path = ""
                file_manifest.append([
                    model._meta.label, object_pk, field_name, original_name,
                    archive_path, state,
                ])
            manifest.append([
                module, model._meta.label, row_count, archive_name,
                coverage["entity"], coverage["user"], coverage["plant"], coverage["date"], coverage["delivery"],
            ])

        _write_user_activity(archive, selected_models, filters, user_cache)
        _write_user_roster(archive, filters)
        _write_user_totals(archive, selected_models, filters)

        manifest_writer, manifest_text = _csv_writer(archive, "manifest/tables.csv")
        manifest_writer.writerow([
            "module", "model", "row_count", "csv_path", "entity_filter",
            "user_filter", "plant_filter", "date_filter", "delivery_filter",
        ])
        manifest_writer.writerows(manifest)
        _close_csv(manifest_text)

        files_writer, files_text = _csv_writer(archive, "manifest/source_files.csv")
        files_writer.writerow(["model", "record_id", "field", "storage_name", "archive_path", "status"])
        files_writer.writerows(file_manifest)
        _close_csv(files_text)

        readme = [
            "Meril-V full data export",
            f"Generated at (UTC): {timezone.now().astimezone(datetime_timezone.utc).isoformat()}",
            f"Generated by: {generated_by.get_username()} (user id {generated_by.pk})",
            f"Entity: {filters['entity'].code if filters.get('entity') else 'All'}",
            f"Plant: {filters['plant'].plant_code if filters.get('plant') else 'All permitted'}",
            f"User: {filters['user'].get_username() if filters.get('user') else 'All'}",
            f"Date range: {filters.get('date_from') or 'All'} through {filters.get('date_to') or 'All'}",
            f"Delivery contains: {filters.get('delivery_no') or 'All'}",
            f"Modules: {', '.join(sorted(selected))}",
            f"Uploaded source files included: {'Yes' if include_files else 'No'}",
            "",
            "Each table CSV preserves model database field names. Foreign keys are exported as *_id values; JSON values remain JSON.",
            "The manifest reports when a requested filter has no applicable field/relation on a table.",
            "user_activity_by_table.csv counts rows grouped by every user relation on the exported models (including scan and delivery actors).",
            "user_scan_delivery_totals.csv pivots accepted scans and delivery/session activity into one row per user.",
            "users_and_roles.csv includes account identity and Meril-V group/permission membership, but never passwords or authentication tokens.",
            "Rejected ScanLog rows have no user foreign key in the current schema and therefore cannot be reliably attributed to a specific scanner.",
        ]
        archive.writestr("README.txt", "\n".join(readme))

    output.seek(0)
    return output


def _styled_append(sheet, values, *, header=False):
    """Append a pre-formatted row to a write-only worksheet."""
    thin = Side(style="thin", color="D9E2F3")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    cells = []
    for value in values:
        if isinstance(value, datetime) and value.tzinfo:
            value = value.replace(tzinfo=None)
        cell = WriteOnlyCell(sheet, value=value)
        cell.border = border
        if header:
            sheet.freeze_panes = "A2"
            cell.fill = PatternFill("solid", fgColor="0B3854")
            cell.font = Font(bold=True, color="FFFFFF")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        elif isinstance(value, datetime):
            cell.number_format = "DD-MM-YYYY HH:MM"
        elif isinstance(value, date):
            cell.number_format = "DD-MM-YYYY"
        cells.append(cell)
    if header:
        for index, value in enumerate(values, start=1):
            width = min(36, max(12, len(str(value)) + 2))
            sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.append(cells)


def build_workbook(filters: dict[str, Any], generated_by) -> tempfile.SpooledTemporaryFile:
    """Export every selected Meril-V table and audit summary to one XLSX workbook."""
    selected = set(filters["modules"])
    available = dict(registered_modules())
    selected_models = [
        (module, model) for module, models in available.items() if module in selected
        for model in models
    ]
    # Direct callers must receive the same access boundary as the view. Never
    # trust caller-supplied scope values to widen the actor's permissions.
    filters = dict(filters)
    filters["_allowed_plants"] = plant_scope(generated_by)
    filters["_allowed_entities"] = entity_scope(generated_by)
    filters["_allowed_users"] = team_scope(generated_by)
    user_model = get_user_model()
    can_view_superusers = bool(getattr(generated_by, "is_superuser", False))
    protected_user_ids = set()
    if not can_view_superusers:
        protected_user_ids = set(
            user_model._default_manager.filter(is_superuser=True).values_list("pk", flat=True)
        )
    output = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024, mode="w+b")
    workbook = Workbook(write_only=True)
    used_names: set[str] = set()

    def sheet_name(label: str) -> str:
        base = re.sub(r"[\\/*?:\[\]]", "_", label)[:31] or "Data"
        name, suffix = base, 2
        while name.casefold() in used_names:
            tail = f"_{suffix}"
            name = f"{base[:31-len(tail)]}{tail}"
            suffix += 1
        used_names.add(name.casefold())
        return name

    def add_sheet(title: str, headers: list[str]):
        sheet = workbook.create_sheet(sheet_name(title))
        _styled_append(sheet, headers, header=True)
        return sheet

    # Outbound is intentionally a single operational sheet: users need one
    # plant/session/delivery view, not a separate tab for every underlying ORM
    # table. Other module combinations retain the detailed workbook layout.
    if selected == {"Outbound & delivery"}:
        _add_outbound_session_sheet(workbook, sheet_name, filters, protected_user_ids)
        workbook.save(output)
        output.seek(0)
        return output

    # A cover sheet makes the scope and every table/filter disposition auditable.
    info = add_sheet("Export info", ["Field", "Value"])
    for key, value in [
        ("Generated at (UTC)", timezone.now().astimezone(datetime_timezone.utc).isoformat()),
        ("Generated by", f"{generated_by.get_username()} (user id {generated_by.pk})"),
        ("Entity filter", filters["entity"].code if filters.get("entity") else "All"),
        ("Plant filter", filters.get("plant").plant_code if filters.get("plant") else "All permitted plants"),
        ("User filter", filters["user"].get_username() if filters.get("user") else "All"),
        ("Date range", f"{filters.get('date_from') or 'All'} through {filters.get('date_to') or 'All'}"),
        ("Delivery number contains", filters.get("delivery_no") or "All"),
        ("Modules", ", ".join(sorted(selected))),
        ("Master data", "Master data and access tables are intentionally excluded; use the Master Data screens/export for those records."),
        ("Superuser identities", "Included for Django superuser exports; otherwise names, emails, account IDs, and direct user references are masked."),
        ("Delivery detail", "When Outbound & delivery is selected, worksheets include delivery/session status, per-user scan counts, scanned serials, and shared delivery pending quantities."),
        ("Pending quantity ownership", "Scanned counts are attributed to each scanner. If users share a delivery, the remaining quantity belongs to the delivery and is not assigned to one user."),
        ("Original scan codes", "Raw scan values are preserved exactly. Parenthesized values such as (01) and (21) are GS1 barcode identifiers, not JSON."),
        ("Long values", "Values too long for an Excel cell are marked in the source sheet."),
        ("Pending serial IDs", "Expected serial IDs are only available if supplied by the source; otherwise pending quantity is reported without inventing serial numbers."),
        ("File uploads", "File binaries and storage metadata are excluded from this operational workbook."),
        ("Credentials", "Password hashes, authentication tokens, and framework auth tables are excluded."),
        ("Rejected scans", "ScanLog rejected rows are included; current schema has no user field to attribute them to a scanner."),
    ]:
        _styled_append(info, [key, value])

    activity = add_sheet("User activity", ["User ID", "Person name", "Email", "Module", "Table", "Actor field", "Records"])
    user_cache = {
        row["pk"]: (
            ("Protected account", "") if row["pk"] in protected_user_ids
            else (f"{row['first_name']} {row['last_name']}".strip() or row["username"], row["email"])
        )
        for row in user_model._default_manager.values("pk", "username", "first_name", "last_name", "email")
    }
    # File paths and long-value overflow are intentionally kept out of the
    # workbook tabs. They are technical metadata, not operational data; the
    # source values remain in their model sheets (with long values shortened
    # to an Excel-safe reference when necessary).
    long_text_counter = 0

    def excel_cell(value, source, record_id, field_name):
        nonlocal long_text_counter
        if not isinstance(value, str):
            return value
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "�", value)
        if len(value) <= 32767:
            return value
        long_text_counter += 1
        entry = long_text_counter
        return f"See Long text details entry {entry}"

    for module, model in selected_models:
        queryset, coverage = _apply_filters(model, model._default_manager.all(), filters)
        fields = list(model._meta.concrete_fields)
        actor_fields = [
            field for field in fields
            if field.is_relation and (field.many_to_one or field.one_to_one)
            and field.related_model is user_model
        ]
        if actor_fields:
            queryset = queryset.select_related(*(field.name for field in actor_fields))
        headers = []
        for field in fields:
            headers.append(field.attname)
            if field in actor_fields:
                headers.append(f"{field.name} name")
        sheet = add_sheet(model._meta.label, headers)
        row_count = 0
        for obj in queryset.iterator(chunk_size=1500):
            row = []
            linked_to_protected_account = any(
                field.is_relation and (field.many_to_one or field.one_to_one)
                and field.related_model is user_model
                and getattr(obj, field.attname) in protected_user_ids
                for field in fields
            )
            for field in fields:
                value = getattr(obj, field.attname)
                if (
                    field.is_relation and (field.many_to_one or field.one_to_one)
                    and field.related_model is user_model
                    and value in protected_user_ids
                ):
                    value = "Protected account"
                if linked_to_protected_account and model.__name__ == "LegacyProfile" and field.name in {
                    "email", "username", "full_name", "role", "avatar_url", "permissions", "raw_data",
                }:
                    value = "[protected]"
                if isinstance(value, (dict, list, tuple, bytes)):
                    value = _human_readable_value(value)
                elif isinstance(value, (date, datetime)):
                    value = value.replace(tzinfo=None) if isinstance(value, datetime) and value.tzinfo else value
                elif isinstance(value, Decimal):
                    value = format(value, "f")
                elif value is not None and not isinstance(value, (str, int, float, bool)):
                    value = str(value)
                if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
                    value = _human_readable_value(value)
                value = excel_cell(value, model._meta.label, obj.pk, field.name)
                row.append(value)
                if field in actor_fields:
                    actor = getattr(obj, field.name, None)
                    if getattr(actor, "pk", None) in protected_user_ids:
                        actor_name = "Protected account"
                    elif actor is None:
                        actor_name = ""
                    else:
                        actor_name = actor.get_full_name() or actor.get_username()
                    row.append(actor_name)
            _styled_append(sheet, row)
            row_count += 1
        for actor_path in _actor_paths(model):
            actor_queryset = queryset
            if filters.get("user"):
                actor_queryset = actor_queryset.filter(**{actor_path: filters["user"].pk})
            rows = (
                actor_queryset.exclude(**{f"{actor_path}__isnull": True})
                .values(actor_path).annotate(record_count=Count("pk")).order_by(actor_path)
            )
            protected_count = 0
            for result in rows.iterator(chunk_size=2000):
                user_id = result[actor_path]
                if user_id in protected_user_ids:
                    protected_count += result["record_count"]
                    continue
                username, email = user_cache.get(user_id, (str(user_id), ""))
                _styled_append(activity, [user_id, username, email, module, model.__name__, actor_path, result["record_count"]])
            if protected_count:
                _styled_append(activity, ["", "Protected account", "", module, model.__name__, actor_path, protected_count])

    if "Outbound & delivery" in selected:
        _add_delivery_progress_sheets(workbook, sheet_name, filters, protected_user_ids)

    # One row per account with the requested per-user scan and delivery metrics.
    totals = add_sheet("User scan-delivery totals", ["User ID", "Person name", "Email", *USER_TOTALS.values()])
    users = user_model._default_manager.all()
    if protected_user_ids:
        users = users.exclude(pk__in=protected_user_ids)
    if filters.get("user"):
        users = users.filter(pk=filters["user"].pk)
    totals_by_user = {
        user.pk: [user.pk, user.get_full_name() or user.get_username(), user.email, *([0] * len(USER_TOTALS))]
        for user in users.only("pk", "username", "email")
    }
    protected_totals = ["", "Protected account", "", *([0] * len(USER_TOTALS))]
    by_name = {model.__name__: model for _module, model in selected_models}
    for (model_name, actor_path), metric in USER_TOTALS.items():
        model = by_name.get(model_name)
        if model is None or actor_path not in _actor_paths(model):
            continue
        queryset, _coverage = _apply_filters(model, model._default_manager.all(), filters)
        if filters.get("user"):
            queryset = queryset.filter(**{actor_path: filters["user"].pk})
        elif filters.get("_allowed_users") is not None:
            queryset = queryset.filter(**{f"{actor_path}__in": filters["_allowed_users"]})
        counts = queryset.exclude(**{f"{actor_path}__isnull": True}).values(actor_path).annotate(n=Count("pk"))
        metric_index = 3 + list(USER_TOTALS.values()).index(metric)
        for row in counts.iterator(chunk_size=2000):
            if row[actor_path] in totals_by_user:
                totals_by_user[row[actor_path]][metric_index] = row["n"]
            elif row[actor_path] in protected_user_ids:
                protected_totals[metric_index] += row["n"]
    for user_id in sorted(totals_by_user):
        _styled_append(totals, totals_by_user[user_id])
    if any(protected_totals[3:]):
        _styled_append(totals, protected_totals)

    roster = add_sheet("Users and roles", [
        "User ID", "Username", "First name", "Last name", "Email", "Active", "Staff",
        "Date joined", "Last login", "Groups", "Meril-V permissions",
    ])
    roster_users = user_model._default_manager.all().prefetch_related(
        "groups__permissions__content_type", "user_permissions__content_type",
    )
    if protected_user_ids:
        roster_users = roster_users.exclude(pk__in=protected_user_ids)
    if filters.get("user"):
        roster_users = roster_users.filter(pk=filters["user"].pk)
    elif filters.get("_allowed_users") is not None:
        roster_users = roster_users.filter(pk__in=filters["_allowed_users"])
    for user in roster_users.iterator(chunk_size=500):
        groups = sorted(user.groups.all(), key=lambda group: group.name.casefold())
        perms = {f"{p.content_type.app_label}.{p.codename}" for p in user.user_permissions.all()}
        for group in groups:
            perms.update(f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.all() if p.content_type.app_label == "merilv")
        _styled_append(roster, [
            user.pk, user.get_username(), user.first_name, user.last_name, user.email,
            user.is_active, user.is_staff,
            _csv_cell(user.date_joined), _csv_cell(user.last_login),
            excel_cell("; ".join(g.name for g in groups) or "None", "Users and roles", user.pk, "groups"),
            excel_cell("; ".join(sorted(perms)) or "None", "Users and roles", user.pk, "Meril-V permissions"),
        ])

    if protected_user_ids and (not filters.get("user") or filters["user"].pk in protected_user_ids):
        _styled_append(roster, ["", "Protected superuser account(s)", "", "", "", "", "", "", "", ""])

    workbook.save(output)
    output.seek(0)
    return output
