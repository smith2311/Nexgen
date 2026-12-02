"""
Uploads read and import in chunks, with memory flat and results unchanged.

* The reader streams the sheet (parsing.iter_file) and gives the same rows
  as the old read-everything reader.
* An import split into chunks of 3 writes exactly what one big chunk writes:
  same records, same summary, same month-wise runs — including duplicates
  inside the file, updates and superseded historic duplicates.
* A cancel between chunks rolls back every chunk already written.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
import datetime as dt
import os
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import Workbook

from reconciliation import importer, parsing, roles
from reconciliation.models import (ReconImportJob, ReconMonthlyRun, ReconRecord,
                                   ReconRunItem, ReconUserAccess, ReconUserVertical,
                                   ReconVerticalGstin, ReconVerticalMaster)

GSTIN = "24AAHCM1406E1Z1"
HEAD = ["EntityName", "EntityGstin", "DocumentNumber", "DocumentType", "GstDocumentDate",
        "GSTDocumentTaxableValue", "GSTDocumentValue"]


def workbook_file(rows, blank_rows_before=0):
    book = Workbook()
    sheet = book.active
    sheet.title = "Reconciliation Export"
    for _ in range(blank_rows_before):
        sheet.append(["note"])
    sheet.append(HEAD)
    for row in rows:
        sheet.append(row)
        sheet.append([None] * len(HEAD))      # blank padding row, must be skipped
    handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    book.save(handle.name)
    handle.close()
    return handle.name


def sheet_row(number, amount="100.00", day=5, doc_type="Invoice"):
    return ["MHPL_GJ", GSTIN, number, doc_type, dt.date(2026, 9, day), Decimal(amount),
            Decimal(amount)]


class StreamingReaderTests(TestCase):

    def test_iter_file_matches_the_old_reader_and_skips_blank_rows(self):
        path = workbook_file([sheet_row(f"INV-{n}") for n in range(5)], blank_rows_before=2)
        try:
            streamed = list(parsing.iter_file(path, "dump.xlsx"))
            self.assertEqual(len(streamed), 5)
            self.assertEqual(streamed, parsing.read_file(path, "dump.xlsx"))
            self.assertEqual(streamed[0]["DocumentNumber"], "INV-0")
        finally:
            os.remove(path)

    def test_unsupported_file_is_refused(self):
        with self.assertRaises(parsing.ReadError):
            list(parsing.iter_file("x.xls", "x.xls"))


@override_settings(RECON_SYNC_JOBS=True)
class ChunkedImportTests(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user("up", "up@merillife.com")
        self.user.groups.add(Group.objects.get_or_create(name=roles.ADMIN)[0])
        ReconUserAccess.objects.create(user=self.user, can_view=True, can_upload=True)
        vertical = ReconVerticalMaster.objects.create(name="MHPL")
        ReconVerticalGstin.objects.create(vertical=vertical, state="GJ", gstin=GSTIN)
        ReconUserVertical.objects.create(user=self.user, vertical=vertical)

    def _job(self, kind, **fields):
        return ReconImportJob.objects.create(
            kind=kind, created_by=self.user, filename="dump.xlsx", vertical_name="MHPL",
            vertical_codes=["MHPL"], **fields)

    def _read_and_import(self, rows):
        path = workbook_file(rows)
        read = self._job(ReconImportJob.KIND_READ, source_path=path)
        importer.run_job(read.pk)
        read.refresh_from_db()
        self.assertEqual(read.state, "done", read.message)
        job = self._job(ReconImportJob.KIND_IMPORT, stage_path=read.stage_path,
                        source_path=path, row_count=read.row_count,
                        summary={**read.summary, "read_job_id": read.pk})
        importer.run_job(job.pk)
        job.refresh_from_db()
        return read, job

    def test_a_file_imports_in_chunks(self):
        rows = [sheet_row(f"INV-{n}", day=1 + n % 20) for n in range(11)]
        with patch.object(importer, "CHUNK_ROWS", 3), \
                patch.object(importer, "READ_PROGRESS_EVERY", 4):
            read, job = self._read_and_import(rows)
        self.assertEqual(job.state, "done", job.message)
        self.assertEqual(read.row_count, 11)
        self.assertEqual(ReconRecord.objects.count(), 11)
        self.assertEqual(job.summary["added"], 11)
        self.assertEqual(sum(ReconMonthlyRun.objects.values_list("record_count", flat=True)), 11)
        self.assertEqual(ReconRunItem.objects.count(), 11)
        self.assertFalse(os.path.exists(read.stage_path))

    def _snapshot(self):
        records = sorted(ReconRecord.objects.values_list(
            "DocumentNumber", "DocumentType", "GSTDocumentTaxableValue", "IsDeleted",
            "DeletedBy"), key=lambda row: tuple(str(value) for value in row))
        runs = sorted(ReconMonthlyRun.objects.values_list(
            "vertical_name", "financial_year", "month", "record_count"))
        return records, runs, ReconRunItem.objects.count()

    def _staged(self, number, amount, day=5):
        return {"EntityName": "MHPL_GJ", "EntityGstin": GSTIN, "DocumentNumber": number,
                "DocumentType": "Invoice", "GstDocumentDate": dt.date(2026, 9, day),
                "GSTDocumentTaxableValue": Decimal(amount), "ReasonRemark": "All Field Ok",
                "Health": "ok"}

    def test_chunk_size_does_not_change_the_result(self):
        # Stored before the upload: one record to update, and a document with
        # two historic copies, of which the older one gets superseded.
        ReconRecord.objects.create(EntityName="MHPL_GJ", EntityGstin=GSTIN,
                                   DocumentNumber="UPD", DocumentType="Invoice",
                                   GstDocumentDate=dt.date(2026, 9, 5), Health="ok",
                                   GSTDocumentTaxableValue=Decimal("1"))
        for stamp in (1, 2):
            ReconRecord.objects.create(
                EntityName="MHPL_GJ", EntityGstin=GSTIN, DocumentNumber="DUP",
                DocumentType="Invoice", GstDocumentDate=dt.date(2026, 9, 5), Health="ok",
                UploadedAt=timezone.now() - dt.timedelta(days=stamp))
        rows = ([self._staged(f"N-{n}", "10", day=1 + n) for n in range(7)] +
                [self._staged("UPD", "55"), self._staged("DUP", "77"),
                 self._staged("N-1", "99", day=2)])        # repeats N-1: last one wins

        results = {}
        for size in (3, 1000):
            try:
                with transaction.atomic():
                    job = self._job(ReconImportJob.KIND_IMPORT, summary={})
                    with patch.object(importer, "CHUNK_ROWS", size):
                        summary = importer._upsert_all(job, rows, "up", "dump.xlsx",
                                                       timezone.now())
                    summary = {k: v for k, v in summary.items() if k != "read_job_id"}
                    results[size] = (summary, self._snapshot())
                    raise RuntimeError("roll back")
            except RuntimeError:
                pass
        self.assertEqual(results[3], results[1000])
        summary, (records, _runs, _items) = results[3]
        self.assertEqual((summary["added"], summary["updated"], summary["skipped_duplicates"],
                          summary["superseded_existing"]), (7, 2, 1, 1))
        self.assertIn(("N-1", "Invoice", Decimal("99.00"), False, ""), records)

    def test_cancel_between_chunks_rolls_back_every_chunk(self):
        rows = [self._staged(f"C-{n}", "10") for n in range(7)]
        job = self._job(ReconImportJob.KIND_IMPORT, summary={})
        calls = {"n": 0}

        def cancel_on_second_chunk(_job):
            calls["n"] += 1
            if calls["n"] == 2:
                raise importer._Cancelled

        with patch.object(importer, "CHUNK_ROWS", 3), \
                patch.object(importer, "_check_cancel", side_effect=cancel_on_second_chunk):
            with self.assertRaises(importer._Cancelled):
                importer._upsert_all(job, rows, "up", "dump.xlsx", timezone.now())
        self.assertEqual(ReconRecord.objects.count(), 0)
        self.assertEqual(ReconMonthlyRun.objects.count(), 0)
