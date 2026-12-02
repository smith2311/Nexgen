"""3PL Consignment API — uploads, documents, status board, dashboard.

Routes (threepl_consignment/urls.py, under /3pl-consignment/api/):
  GET   /3pl-consignment/api/dashboard/            dashboard JSON, incl. the status board (filters as query params)
  POST  /3pl-consignment/api/upload/               multipart `file` = Shipments Report or Usage sheet (.xlsx)
                                                 + `files` = documents dropped with it
  POST  /3pl-consignment/api/manual/               multipart `payload` (JSON) + `pod_files`
  POST  /3pl-consignment/api/manual-items/         multipart `file` = item list → lines for the form (nothing saved)
  GET   /3pl-consignment/api/delivery-note/?dn=    one note: lines, salesperson, proof of delivery
  POST  /3pl-consignment/api/delivery-note/        set a note's salesperson (JSON)
  POST  /3pl-consignment/api/account-salesperson/  hand an account to a salesperson by name (JSON)
  GET   /3pl-consignment/api/salespeople/          salesperson master + every account's owner
  POST  /3pl-consignment/api/salespeople/          add or change a salesperson (JSON; `id` to change)
  POST  /3pl-consignment/api/salespeople/assign/   hand an account to a salesperson by id, or to nobody
  GET   /3pl-consignment/api/reminders/            who would get an email of the documents still to upload
  POST  /3pl-consignment/api/reminders/            email them (JSON `keys`); threepl_reminders.TEST_RECIPIENT
                                                 gets every mail while testing
  GET   /3pl-consignment/api/reminders/email/?key= one person's reminder as it would be emailed (HTML)
  GET   /3pl-consignment/api/usage-day/?hospital=&date=  one day's surgery use, usage form / PO, sales invoice
  POST  /3pl-consignment/api/documents/            multipart `kind` + `files` + `delivery_note` (pod), or
                                                 `hospital` + `usage_date`… (usage / invoice — one file, many days)
  GET   /3pl-consignment/api/documents/<id>/file/  open a document
  DELETE /3pl-consignment/api/documents/<id>/      remove a document
  GET   /3pl-consignment/api/consignees/           consignee → country mapping
  PATCH /3pl-consignment/api/consignees/<id>/      set display_name / country
  GET   /3pl-consignment/api/template/[?kind=usage|items]  empty Shipments Report (Usage sheet, item list)
  GET   /3pl-consignment/api/uploads/<id>/file/    the original file of a past upload
  GET   /3pl-consignment/api/uploads/<id>/impact/  what deleting an upload would remove or restore
  DELETE /3pl-consignment/api/uploads/<id>/        delete an upload and everything it brought in
  POST  /3pl-consignment/api/consumption/          record a surgery use (JSON, or multipart `payload` +
                                                 `usage_files` / `invoice_files` for that day)
  POST  /3pl-consignment/api/consumption/<id>/void/  void an entry with a reason
  PATCH /3pl-consignment/api/consumption/<id>/       change an entry (3PL admins)
  POST  /3pl-consignment/api/returns/                mark units a hospital handed back (JSON)
  POST  /3pl-consignment/api/returns/<id>/void/      void a marked return with a reason
  PATCH /3pl-consignment/api/returns/<id>/           change a marked return (3PL admins)
  GET   /3pl-consignment/api/audit/                  the audit log (3PL admins; action, q, from, to, before)
  POST  /3pl-consignment/api/label/                parse a GS1 label scan
  POST  /3pl-consignment/api/lot-expiry/           set or clear a lot's expiry date
  GET   /3pl-consignment/api/reports/inventory/    hospital inventory (.xlsx)
  GET   /3pl-consignment/api/reports/ageing/       shipping ageing by product and by unit (.xlsx)
  GET   /3pl-consignment/api/reports/usage/        internal usage (.xlsx)
  GET   /3pl-consignment/api/reports/monthly/      monthly reconciliation (.pdf)
"""

import json
import logging

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import audit
from . import documents
from . import reminders
from . import reports
from . import service as svc
from . import stock
from . import usage
from .models import Consignee, Consumption, Document, LotExpiry, StockReturn, Upload
from .access import can_access, is_admin

logger = logging.getLogger(__name__)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _bad(message):
    return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)


def _payload(request):
    """A multipart form's JSON `payload` field, or None when it cannot be read."""
    try:
        data = json.loads(request.data.get("payload") or "{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _text(request, key, limit):
    return " ".join(str(request.data.get(key) or "").split())[:limit]


def _what(entry):
    """How the audit log names a surgery use or a marked return."""
    kind = "Use" if isinstance(entry, Consumption) else "Return"
    serial = f" serial {entry.serial_number}" if entry.serial_number else ""
    return (f"{kind} #{entry.id} · {entry.consignee.display_name} · {entry.item_description or entry.item_code}"
            f" lot {entry.lot or '—'}{serial}")


class ThreePLViewSet(viewsets.ViewSet):
    """Everything the 3PL Consignment page does — members of the 3PL Consignment group only."""

    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not can_access(request.user):
            self.permission_denied(request, message="You do not have access to 3PL Consignment.")

    def _admin_only(self, request):
        if not is_admin(request.user):
            self.permission_denied(request, message="Only a 3PL admin can do this.")

    @action(detail=False, methods=["get"])
    def dashboard(self, request):
        return Response({**svc.build_dashboard(request.query_params), "is_admin": is_admin(request.user)})

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser])
    def upload(self, request):
        file_obj = request.FILES.get("file")
        if not file_obj:
            return _bad("Choose the Shipments Report or Usage sheet (.xlsx) to upload.")
        try:
            result = svc.import_upload(file_obj, request.FILES.getlist("files"), request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info(
            "3PL %s upload %s by %s: %s rows imported, %s skipped, %s document(s)",
            result["upload"]["source"],
            file_obj.name,
            request.user.username,
            result["upload"]["rows_imported"],
            result["upload"]["rows_skipped"],
            result.get("documents", 0),
        )
        u = result["upload"]
        audit.record(request.user, "upload", file_obj.name,
                     f"{'Usage sheet' if u['source'] == 'usage' else 'Shipments Report'}: {u['rows_imported']} row(s) "
                     f"imported, {u['rows_skipped']} skipped, {result.get('documents', 0)} document(s)")
        return Response(result)

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser])
    def manual(self, request):
        data = _payload(request)
        if data is None:
            return _bad("The entry could not be read — reload the page and try again.")
        files = {kind: request.FILES.getlist(f"{kind}_files") for kind in documents.NOTE_KINDS}
        dn = str(data.get("delivery_note") or "").strip()
        before = svc.note_snapshot(dn)
        try:
            result = svc.record_manual_delivery(data, files, request.user)
        except svc.DeliveryNoteExists as exc:
            return Response({"error": str(exc), "exists": True, "can_replace": exc.can_replace},
                            status=status.HTTP_409_CONFLICT)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL manual entry %s by %s: %s lines, %s document(s)", result["upload"]["filename"],
                    request.user.username, result["upload"]["rows_imported"], result["documents"])
        audit.record(request.user, "note_edited" if result["replaced"] else "note_entered", f"DN {dn}",
                     f"{result['upload']['rows_imported']} line(s) · shipped {data.get('ship_date')} to "
                     f"{data.get('ship_to_desc')} · shipment {data.get('shipment_id')}"
                     + (f" · {result['documents']} document(s)" if result["documents"] else ""),
                     changes=audit.diff(before, svc.note_snapshot(dn)) if result["replaced"] else None)
        return Response(result, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path="manual-items", parser_classes=[MultiPartParser, FormParser])
    def manual_items(self, request):
        file_obj = request.FILES.get("file")
        if not file_obj:
            return _bad("Choose the item list (.xlsx) to import.")
        try:
            return Response(svc.read_item_sheet(file_obj))
        except ValueError as exc:
            return _bad(str(exc))

    @action(detail=False, methods=["get", "post"], url_path="delivery-note", parser_classes=[JSONParser])
    def delivery_note(self, request):
        try:
            if request.method == "POST":
                dn = svc.update_salesperson(request.data, request.user)
                logger.info("3PL salesperson of DN %s set by %s", dn, request.user.username)
                audit.record(request.user, "note_salesperson", f"DN {dn}",
                             f"Salesperson: {request.data.get('salesperson_name') or 'nobody'}")
                return Response(svc.delivery_note_detail(dn))
            params = request.query_params
            return Response(svc.delivery_note_detail(params.get("dn", ""), params.get("upload", "")))
        except ValueError as exc:
            return _bad(str(exc))

    @action(detail=False, methods=["post"], url_path="account-salesperson", parser_classes=[JSONParser])
    def account_salesperson(self, request):
        try:
            cleared = svc.update_account_salesperson(request.data, request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL account %s assigned to %s by %s (%s note(s) let go of another name)",
                    request.data.get("hospital"), request.data.get("salesperson_name"), request.user.username, cleared)
        audit.record(request.user, "account_salesperson", request.data.get("hospital"),
                     f"Account salesperson: {request.data.get('salesperson_name') or 'nobody'}")
        return Response({"cleared": cleared})

    @action(detail=False, methods=["get", "post"], parser_classes=[JSONParser])
    def salespeople(self, request):
        """The salesperson master: GET it, or POST one person (with `id` to change them)."""
        try:
            if request.method == "POST":
                body = svc.save_salesperson(request.data, request.user)
                logger.info("3PL salesperson %s saved by %s", request.data.get("name"), request.user.username)
                audit.record(request.user, "salesperson_saved", request.data.get("name"),
                             " · ".join(str(request.data.get(k) or "") for k in ("email", "phone", "country")
                                        if request.data.get(k)) or ("Changed" if request.data.get("id") else "Added"))
                return Response(body)
            return Response(svc.salesperson_master())
        except ValueError as exc:
            return _bad(str(exc))

    @action(detail=False, methods=["get", "post"], url_path="reminders", parser_classes=[JSONParser])
    def reminder_list(self, request):
        """GET: who would get a reminder of the documents still to upload. POST {keys}: email them."""
        if request.method == "GET":
            return Response(reminders.preview())
        keys = request.data.get("keys")
        if not isinstance(keys, list) or not keys:
            return _bad("Choose who to remind.")
        result = reminders.send([str(k) for k in keys], request.user)
        logger.info("3PL reminders by %s: %d sent, %d failed, %d skipped", request.user.username,
                    len(result["sent"]), len(result["failed"]), len(result["skipped"]))
        audit.record(request.user, "reminders_sent", f"{len(keys)} salesperson(s)",
                     f"{len(result['sent'])} sent, {len(result['failed'])} failed, {len(result['skipped'])} skipped")
        return Response(result)

    @action(detail=False, methods=["get"], url_path="reminders/email")
    def reminder_email(self, request):
        """One person's reminder exactly as it would be emailed (?key=)."""
        digest = reminders.find(request.query_params.get("key", ""))
        if digest is None:
            return Response({"error": "Nothing is pending for them any more."}, status=status.HTTP_404_NOT_FOUND)
        return HttpResponse(reminders.render(digest)[2], content_type="text/html; charset=utf-8")

    @action(detail=False, methods=["post"], url_path="salespeople/assign", parser_classes=[JSONParser])
    def assign_account(self, request):
        try:
            body = svc.assign_account(request.data, request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL account %s assigned to salesperson %s by %s", request.data.get("hospital"),
                    request.data.get("salesperson_id"), request.user.username)
        audit.record(request.user, "account_salesperson", request.data.get("hospital"),
                     f"Assigned to salesperson #{request.data.get('salesperson_id') or '— nobody'}")
        return Response(body)

    @action(detail=False, methods=["get"], url_path="usage-day")
    def usage_day(self, request):
        try:
            return Response(svc.usage_day_detail(request.query_params.get("hospital", ""),
                                                 request.query_params.get("date", "")))
        except ValueError as exc:
            return _bad(str(exc))

    @action(detail=False, methods=["post"], url_path="documents", parser_classes=[MultiPartParser, FormParser])
    def add_documents(self, request):
        kind = _text(request, "kind", 10)
        try:
            files = documents.read_files(request.FILES.getlist("files"))
            if not files:
                raise ValueError("Choose the file(s) to attach.")
            if kind in documents.DAY_KINDS:
                # One file may cover several days of use: usage_date repeats.
                days = [svc._parse_date(v) for v in request.data.getlist("usage_date")]
                if not days or None in days:
                    raise ValueError("Give the day(s) of use as YYYY-MM-DD.")
                hospital = _text(request, "hospital", 255)
                target = f"{hospital} {', '.join(map(str, days))}"
                stored = documents.attach_to_days(hospital, days, kind, files, request.user)
            elif kind in documents.NOTE_KINDS:
                target = f"DN {_text(request, 'delivery_note', 50)}"
                stored = documents.attach_to_note(_text(request, "delivery_note", 50), kind, files, request.user)
            else:
                raise ValueError("Choose what the document is: proof of delivery, usage form / PO or sales invoice.")
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL %s: %s %s file(s) attached by %s", target, len(stored), kind, request.user.username)
        audit.record(request.user, "documents_added", target,
                     f"{documents.KINDS.get(kind, kind)}: " + ", ".join(d.original_filename for d in stored))
        return Response({"stored": len(stored), "skipped": len(files) - len(stored),
                         "documents": [documents.document_row(d) for d in stored]}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path=r"documents/(?P<document_id>\d+)/file")
    def document_file(self, request, document_id=None):
        document = get_object_or_404(Document, pk=document_id)
        response = HttpResponse(bytes(document.file_data), content_type=document.content_type)
        # Inline, so a PDF or photo opens in the browser; the type is one
        # threepl_documents chose from the extension, never the uploader's claim.
        response["Content-Disposition"] = content_disposition_header(False, document.original_filename)
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @action(detail=False, methods=["delete"], url_path=r"documents/(?P<document_id>\d+)")
    def delete_document(self, request, document_id=None):
        document = get_object_or_404(
            Document.objects.defer("file_data").select_related("delivery_note", "consignee"), pk=document_id
        )
        if document.delivery_note_id:
            target = f"DN {document.delivery_note.delivery_note}"
        else:
            target = f"{document.consignee.display_name if document.consignee_id else ''} {document.usage_date or ''}"
        document.delete()
        logger.info("3PL %s %s (%s) removed by %s", document.kind, document_id, document.original_filename,
                    request.user.username)
        audit.record(request.user, "document_removed", target.strip(),
                     f"{documents.KINDS.get(document.kind, document.kind)}: {document.original_filename}")
        return Response({"removed": int(document_id)})

    @action(detail=False, methods=["get"])
    def consignees(self, request):
        return Response({"consignees": svc.consignee_rows(), "country_options": svc.COUNTRIES})

    @action(
        detail=False,
        methods=["patch"],
        url_path=r"consignees/(?P<consignee_id>\d+)",
        parser_classes=[JSONParser],
    )
    def update_consignee(self, request, consignee_id=None):
        consignee = get_object_or_404(Consignee, pk=consignee_id)
        before = {"display_name": consignee.display_name, "country": consignee.country}
        try:
            svc.update_consignee(consignee, request.data, request.user)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        changes = audit.diff(before, {"display_name": consignee.display_name, "country": consignee.country})
        if changes:
            audit.record(request.user, "consignee_changed", consignee.ship_to_desc, changes=changes)
        return Response({"consignees": svc.consignee_rows()})

    @action(detail=False, methods=["get"], url_path=r"uploads/(?P<upload_id>\d+)/impact")
    def upload_impact(self, request, upload_id=None):
        """What deleting an upload would remove or restore — shown before the delete is confirmed."""
        upload = get_object_or_404(Upload.objects.defer("file_data"), pk=upload_id)
        return Response(svc.upload_deletion_preview(upload))

    @action(detail=False, methods=["delete"], url_path=r"uploads/(?P<upload_id>\d+)")
    def delete_upload(self, request, upload_id=None):
        upload = get_object_or_404(Upload.objects.defer("file_data"), pk=upload_id)
        summary = svc.delete_upload(upload, request.user)
        logger.warning(
            "3PL upload %s (%s) deleted by %s: %s lines, %s notes removed, %s restored, %s uses, %s documents",
            upload_id, summary["upload"]["filename"], request.user.username, summary["lines"],
            summary["notes_removed"], summary["notes_restored"], summary["uses"], summary["documents"],
        )
        audit.record(request.user, "upload_deleted", summary["upload"]["filename"],
                     f"{summary['lines']} line(s), {summary['notes_removed']} note(s) removed, "
                     f"{summary['notes_restored']} restored, {summary['uses']} use(s), "
                     f"{summary['documents']} document(s)")
        return Response(summary)

    @action(detail=False, methods=["get"], url_path=r"uploads/(?P<upload_id>\d+)/file")
    def upload_file(self, request, upload_id=None):
        upload = get_object_or_404(Upload, pk=upload_id)
        if not upload.file_size:
            return Response({"error": "This upload's original file was not kept."}, status=status.HTTP_404_NOT_FOUND)
        response = HttpResponse(
            bytes(upload.file_data),
            content_type=XLSX,
        )
        stamp = upload.uploaded_at.strftime("%Y%m%d_%H%M")
        name = upload.original_filename.rsplit(".", 1)[0].replace('"', "")
        response["Content-Disposition"] = f'attachment; filename="{name}_{stamp}.xlsx"'
        return response

    @action(detail=False, methods=["post"], parser_classes=[JSONParser, MultiPartParser, FormParser])
    def consumption(self, request):
        # Multipart when that day's usage form / sales invoice comes along; plain JSON otherwise.
        data = _payload(request) if "payload" in request.data else request.data
        if data is None:
            return _bad("The entry could not be read — reload the page and try again.")
        files = {kind: request.FILES.getlist(f"{kind}_files") for kind in documents.DAY_KINDS}
        try:
            entry, stored = usage.record_with_form(data, files, request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL consumption %s recorded by %s (%s document(s))", entry.id, request.user.username, stored)
        audit.record(request.user, "use_recorded", _what(entry),
                     f"{entry.quantity} unit(s) used on {entry.consumption_date:%d.%m.%Y}"
                     + (f" · case {entry.patient_reference}" if entry.patient_reference else "")
                     + (f" · {stored} document(s)" if stored else ""))
        return Response({"entry": stock.consumption_row(entry), "documents": stored}, status=status.HTTP_201_CREATED)

    def _void(self, request, entry, action, row):
        try:
            stock.void_entry(entry, request.data.get("reason"), request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL %s voided by %s", _what(entry), request.user.username)
        audit.record(request.user, action, _what(entry), f"Voided: {entry.void_reason}")
        return Response({"entry": row(entry)})

    def _edit(self, request, entry, action, row):
        self._admin_only(request)
        try:
            changes = stock.edit_entry(entry, request.data, request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL %s edited by %s: %s", _what(entry), request.user.username, changes)
        audit.record(request.user, action, _what(entry), changes=changes)
        return Response({"entry": row(entry)})

    @action(detail=False, methods=["post"], url_path=r"consumption/(?P<entry_id>\d+)/void", parser_classes=[JSONParser])
    def void_consumption(self, request, entry_id=None):
        entry = get_object_or_404(Consumption.objects.select_related("consignee"), pk=entry_id)
        return self._void(request, entry, "use_voided", stock.consumption_row)

    @action(detail=False, methods=["patch"], url_path=r"consumption/(?P<entry_id>\d+)", parser_classes=[JSONParser])
    def edit_consumption(self, request, entry_id=None):
        entry = get_object_or_404(Consumption.objects.select_related("consignee"), pk=entry_id)
        return self._edit(request, entry, "use_edited", stock.consumption_row)

    @action(detail=False, methods=["post"], url_path="returns", parser_classes=[JSONParser])
    def returns(self, request):
        try:
            entry = stock.record_return(request.data, request.user)
        except ValueError as exc:
            return _bad(str(exc))
        logger.info("3PL return %s marked by %s", entry.id, request.user.username)
        audit.record(request.user, "return_marked", _what(entry),
                     f"{entry.quantity} unit(s) handed back on {entry.return_date:%d.%m.%Y}"
                     + (f" · {entry.reason}" if entry.reason else ""))
        return Response({"entry": stock.return_row(entry)}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path=r"returns/(?P<entry_id>\d+)/void", parser_classes=[JSONParser])
    def void_return(self, request, entry_id=None):
        entry = get_object_or_404(StockReturn.objects.select_related("consignee"), pk=entry_id)
        return self._void(request, entry, "return_voided", stock.return_row)

    @action(detail=False, methods=["patch"], url_path=r"returns/(?P<entry_id>\d+)", parser_classes=[JSONParser])
    def edit_return(self, request, entry_id=None):
        entry = get_object_or_404(StockReturn.objects.select_related("consignee"), pk=entry_id)
        return self._edit(request, entry, "return_edited", stock.return_row)

    @action(detail=False, methods=["get"], url_path="audit")
    def audit_log(self, request):
        self._admin_only(request)
        return Response(audit.page(request.query_params))

    @action(detail=False, methods=["post"], parser_classes=[JSONParser])
    def label(self, request):
        try:
            return Response(stock.parse_label(request.data.get("raw")))
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=["post"], url_path="lot-expiry", parser_classes=[JSONParser])
    def lot_expiry(self, request):
        item_code, lot = _text(request, "item_code", 50), _text(request, "lot", 100)
        before = LotExpiry.objects.filter(item_code=item_code, lot=lot).values_list("expiry_date", flat=True).first()
        try:
            saved = stock.set_lot_expiry(request.data, request.user)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        after = saved.expiry_date if saved else None
        if before != after:
            audit.record(request.user, "lot_expiry", f"{item_code} lot {lot}", changes={"expiry_date": [before, after]})
        return Response({"expiry_date": saved.expiry_date.isoformat() if saved else None})

    @action(detail=False, methods=["get"], url_path=r"reports/(?P<kind>inventory|ageing|usage|monthly)")
    def report(self, request, kind=None):
        params = request.query_params
        if kind == "inventory":
            body, name = reports.inventory_workbook(params)
        elif kind == "ageing":
            body, name = reports.ageing_workbook(params)
        elif kind == "usage":
            body, name = reports.usage_workbook(params)
        else:
            try:
                body, name = reports.monthly_pdf(params, request.user)
            except ValueError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        content_type = "application/pdf" if name.endswith(".pdf") else XLSX
        audit.record(request.user, "report_exported", name,
                     " · ".join(f"{k}={v}" for k, v in params.items() if v) or "No filters")
        response = HttpResponse(body, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response

    @action(detail=False, methods=["get"])
    def template(self, request):
        kind = request.query_params.get("kind")
        if kind == "usage":
            body, name = usage.template_workbook(), "3PL_Usage_template.xlsx"
        elif kind == "items":
            body, name = svc.item_template_workbook(), "3PL_Item_list_template.xlsx"
        else:
            body, name = svc.template_workbook(), "3PL_Shipments_Report_template.xlsx"
        response = HttpResponse(body, content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response
