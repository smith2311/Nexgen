"""Private, size-limited chunked uploads and formula-safe exports.

The piece size is shrunk to a few bytes here so a small CSV still goes up in
several pieces and every rule — order, size, ownership, clean-up — is exercised.
"""
import io
import os
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from core import chunked_upload, sheet_safety
from reconciliation import exports, roles
from reconciliation.models import (ReconImportJob, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)

PIECE = 16
CSV = (b"EntityName,EntityGstin,DocumentNumber,DocumentType\n"
       b"MHPL_GJ,24AAHCM1404G1ZZ,DOC-1,Invoice\n"
       b"MHPL_GJ,24AAHCM1404G1ZZ,DOC-2,Invoice\n")
UPLOAD_ID = "a" * 32


def _pieces(data, size=PIECE):
    return [data[i:i + size] for i in range(0, len(data), size)]


class _MediaSandbox(TestCase):
    def setUp(self):
        # Keep the sandbox on the same writable volume as the checkout.  The
        # Windows packaged runner can deny os.replace() in its virtualised
        # AppData temp directory even though ordinary file writes succeed.
        self.media = tempfile.mkdtemp(prefix=".chunked-upload-test-", dir=os.path.dirname(__file__))
        self.private_media = os.path.join(self.media, "private")
        self.override = override_settings(
            MEDIA_ROOT=self.media,
            PRIVATE_MEDIA_ROOT=self.private_media,
            RECON_SYNC_JOBS=True,
        )
        self.override.enable()
        self.piece_size = patch.object(chunked_upload, "CHUNK_BYTES", PIECE)
        self.piece_size.start()

    def tearDown(self):
        self.piece_size.stop()
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)


class ChunkedUploadTests(_MediaSandbox):
    def setUp(self):
        super().setUp()
        master = ReconVerticalMaster.objects.create(code="MHPL", name="MHPL")
        ReconVerticalGstin.objects.create(vertical=master, state="GJ", gstin="24AAHCM1404G1ZZ")
        self.user = get_user_model().objects.create_user("uploader", "u@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_upload=True, can_export=True)
        ReconUserVertical.objects.create(user=self.user, vertical=master)
        self.client.force_login(self.user)
        self.chunk_url = reverse("reconciliation:upload_chunk")

    def _send(self, index, piece, total=None, upload_id=UPLOAD_ID, name="dump.csv"):
        pieces = total or len(_pieces(CSV))
        return self.client.post(self.chunk_url, {
            "upload_id": upload_id, "index": index, "total_chunks": pieces, "size": len(CSV),
            "filename": name, "chunk": io.BytesIO(piece),
        })

    def _send_all(self):
        for index, piece in enumerate(_pieces(CSV)):
            response = self._send(index, piece)
            self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_pieces_reassemble_into_the_original_file(self):
        self.assertTrue(self._send_all()["complete"])
        claimed = chunked_upload.claim(self.user, UPLOAD_ID)
        self.assertEqual((claimed.name, claimed.read()), ("dump.csv", CSV))
        claimed.close()

    def test_the_upload_view_reads_the_assembled_file_and_removes_the_pieces(self):
        self._send_all()
        response = self.client.post(reverse("reconciliation:upload"), {"upload_id": UPLOAD_ID})
        self.assertEqual(response.status_code, 200, response.content)
        job = ReconImportJob.objects.get(pk=response.json()["job"]["id"])
        self.assertEqual(job.filename, "dump.csv")
        self.assertIsNone(chunked_upload.claim(self.user, UPLOAD_ID))
        self.assertFalse(os.listdir(os.path.join(
            self.private_media, "chunked_uploads", str(self.user.pk))))

    def test_an_unfinished_upload_is_refused(self):
        self._send(0, _pieces(CSV)[0])
        response = self.client.post(reverse("reconciliation:upload"), {"upload_id": UPLOAD_ID})
        self.assertEqual(response.status_code, 400)
        self.assertIn("did not finish", response.json()["error"])

    def test_a_skipped_piece_is_refused(self):
        self._send(0, _pieces(CSV)[0])
        response = self._send(2, _pieces(CSV)[2])
        self.assertEqual(response.status_code, 400)

    def test_a_short_piece_is_refused(self):
        response = self._send(0, _pieces(CSV)[0][:-1])
        self.assertEqual(response.status_code, 400)

    def test_a_resent_piece_is_accepted_once(self):
        first = _pieces(CSV)[0]
        self._send(0, first)
        self._send(1, _pieces(CSV)[1])
        self.assertEqual(self._send(1, _pieces(CSV)[1]).status_code, 200)   # retried
        for index, piece in enumerate(_pieces(CSV)[2:], start=2):
            self._send(index, piece)
        claimed = chunked_upload.claim(self.user, UPLOAD_ID)
        self.assertEqual(claimed.read(), CSV)
        claimed.close()

    def test_someone_else_cannot_claim_the_upload(self):
        self._send_all()
        other = get_user_model().objects.create_user("other", "o@merillife.com")
        self.assertIsNone(chunked_upload.claim(other, UPLOAD_ID))

    def test_only_spreadsheets_are_accepted(self):
        response = self._send(0, _pieces(CSV)[0], name="evil.exe")
        self.assertEqual(response.status_code, 400)

    def test_a_malformed_id_is_refused(self):
        response = self._send(0, _pieces(CSV)[0], upload_id="../../etc/passwd")
        self.assertEqual(response.status_code, 400)

    def test_people_without_upload_rights_cannot_send_pieces(self):
        viewer = get_user_model().objects.create_user("viewer", "v@merillife.com")
        self.client.force_login(viewer)
        response = self._send(0, _pieces(CSV)[0])
        self.assertIn(response.status_code, (302, 403))

    def test_pieces_are_stored_under_private_media(self):
        self._send(0, _pieces(CSV)[0])
        private_part = os.path.join(
            self.private_media, "chunked_uploads", str(self.user.pk), f"{UPLOAD_ID}.part")
        public_part = os.path.join(
            self.media, "chunked_uploads", str(self.user.pk), f"{UPLOAD_ID}.part")
        self.assertTrue(os.path.isfile(private_part))
        self.assertFalse(os.path.exists(public_part))

    @override_settings(CHUNKED_UPLOAD_MAX_BYTES=len(CSV) - 1)
    def test_total_size_limit_is_enforced_by_the_server(self):
        response = self._send(0, _pieces(CSV)[0])
        self.assertEqual(response.status_code, 413)
        self.assertIn("limit", response.json()["error"])
        self.assertFalse(os.path.exists(os.path.join(
            self.private_media, "chunked_uploads", str(self.user.pk), f"{UPLOAD_ID}.part")))


class FormulaSafeExportTests(TestCase):
    def test_write_only_sheets_store_formulas_as_text(self):
        book = exports.Workbook(write_only=True)
        sheet = book.create_sheet("x")
        sheet.append(["=HYPERLINK(\"http://evil\")", "plain", 5, None])
        sheet.append([exports.WriteOnlyCell(sheet, value="=1+1")])
        handle = io.BytesIO()
        book.save(handle)
        handle.seek(0)
        rows = list(load_workbook(handle).active.iter_rows(values_only=True))
        self.assertEqual(rows[0][:3], ("'=HYPERLINK(\"http://evil\")", "plain", 5))
        self.assertEqual(rows[1][0], "'=1+1")

    def test_a_normal_workbook_is_cleaned_before_saving(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active["A1"] = "=cmd|' /C calc'!A0"
        book.active["A2"] = "-5"
        sheet_safety.neutralise_workbook(book)
        self.assertEqual(book.active["A1"].value, "'=cmd|' /C calc'!A0")
        self.assertEqual(book.active["A1"].data_type, "s")
        self.assertEqual(book.active["A2"].value, "-5")

    def test_csv_fields_that_excel_would_run_are_quoted(self):
        out = io.StringIO()
        sheet_safety.csv_writer(out).writerows([["=1+1", "+cmd", "@SUM(A1)", "-5", "3.2", "ok"]])
        self.assertEqual(out.getvalue().strip(), "'=1+1,'+cmd,'@SUM(A1),-5,3.2,ok")
