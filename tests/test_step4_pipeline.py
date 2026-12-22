"""
tests/test_step4_pipeline.py
----------------------------
Unit & integration tests for Step 4 modules:
- `data_validator.py`
- `database.py` (graceful offline degradation)
- `excel_report.py` (4-sheet structure, headers, rows, embedded chart)
- `pipeline.py` (end-to-end orchestration)
- `app.py` (FastAPI endpoints via TestClient)
"""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient
from openpyxl import load_workbook

from app import app
from data_validator import (
    validate_email,
    validate_phone,
    validate_single_document,
)
from database import MySQLRepository
from document_classifier import ClassificationResult
from excel_report import generate_excel_bytes
from openai_extractor import AIExtractionResult, ExtractedFields
from pdf_extractor import ExtractedDocument
from pipeline import process_documents_batch


def _make_extracted(
    doc_id: str,
    filename: str,
    *,
    is_dup: bool = False,
    dup_of: str | None = None,
    ocr_used: bool = False,
    ocr_conf: float | None = None,
    sha: str = "a" * 64,
) -> ExtractedDocument:
    return ExtractedDocument(
        document_id=doc_id,
        original_filename=filename,
        doc_format="pdf",
        sha256_hash=sha,
        full_text="Sample extracted content",
        extraction_method="ocr_pdf" if ocr_used else "direct_pdf",
        extraction_status="success",
        page_count=1,
        char_count=24,
        word_count=3,
        is_scanned=ocr_used,
        ocr_used=ocr_used,
        ocr_confidence=ocr_conf,
        is_duplicate=is_dup,
        duplicate_of_id=dup_of,
    )


class TestDataValidator(unittest.TestCase):
    def test_email_and_phone_regex(self) -> None:
        self.assertTrue(validate_email("billing@iota-analytics.com"))
        self.assertFalse(validate_email("bad-email@@example"))
        self.assertFalse(validate_email("missing-tld@localhost"))

        self.assertTrue(validate_phone("+91 98765-43210"))
        self.assertTrue(validate_phone("+1 (415) 555-0148"))
        self.assertFalse(validate_phone("12345"))
        self.assertFalse(validate_phone("abc-def-ghij"))

    def test_detects_missing_invoice_number_and_bad_email(self) -> None:
        ext = _make_extracted("DOC-1", "inv.pdf")
        ai = AIExtractionResult(
            document_id="DOC-1",
            status="success",
            fields=ExtractedFields(
                names=["Acme Corp"],
                emails=["bad@@domain"],
                important_dates=["2026-12-01"],
                invoice_number=None,
            ),
        )
        cls = ClassificationResult("DOC-1", "Invoices", 0.92, "openai")
        rec, dup = validate_single_document(ext, ai, cls)
        self.assertIsNone(dup)
        self.assertEqual(rec.validation_status, "Invalid")
        codes = {i.error_code for i in rec.issues}
        self.assertIn("INVALID_EMAIL_FORMAT", codes)
        self.assertIn("MISSING_INVOICE_NUMBER", codes)

    def test_detects_semantic_duplicate_record_by_invoice_number(self) -> None:
        seen: dict[str, str] = {}
        cls = ClassificationResult("D1", "Invoices", 0.95, "openai")
        ai1 = AIExtractionResult(
            document_id="D1",
            status="success",
            fields=ExtractedFields(
                names=["Acme"],
                invoice_number="INV-500",
                important_dates=["2026-12-10"],
            ),
        )
        rec1, dup1 = validate_single_document(
            _make_extracted("D1", "inv_digital.pdf", sha="1" * 64),
            ai1,
            cls,
            seen_record_fingerprints=seen,
        )
        self.assertIsNone(dup1)
        self.assertEqual(rec1.duplicate_status, "Unique")

        ai2 = AIExtractionResult(
            document_id="D2",
            status="success",
            fields=ExtractedFields(
                names=["Acme"],
                invoice_number="inv-500",  # Same invoice number, different file hash
                important_dates=["2026-12-10"],
            ),
        )
        rec2, dup2 = validate_single_document(
            _make_extracted("D2", "inv_scan.pdf", sha="2" * 64),
            ai2,
            ClassificationResult("D2", "Invoices", 0.95, "openai"),
            seen_record_fingerprints=seen,
        )
        self.assertIsNotNone(dup2)
        self.assertEqual(rec2.duplicate_status, "Duplicate Record")
        self.assertEqual(rec2.duplicate_of_id, "D1")


class TestDatabaseAndExcelAndPipeline(unittest.TestCase):
    def test_mysql_repository_degrades_gracefully_offline(self) -> None:
        repo = MySQLRepository()
        status = repo.health_check()
        self.assertIsInstance(status.available, bool)
        self.assertTrue(bool(status.message))

    def test_excel_report_has_required_four_sheets_and_chart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "inv1.txt"
            p2 = Path(tmp) / "inv1_copy.txt"
            p1.write_text(
                "INVOICE INV-999\nFrom: Alpha Co\nDate: 2026-12-20\n"
                "Email: billing@alpha.example\nAmount Due: USD 100.00",
                encoding="utf-8",
            )
            p2.write_bytes(p1.read_bytes())

            batch = process_documents_batch(
                [p1, p2],
                enable_ocr=False,
                use_offline_fallback=True,
                persist_to_db=False,
                output_excel_path=Path(tmp) / "report.xlsx",
            )
            xlsx_bytes = generate_excel_bytes(
                batch.records, batch.issues, batch.duplicates, batch.rejected, batch_id=batch.batch_id
            )
            wb = load_workbook(io.BytesIO(xlsx_bytes))
            self.assertEqual(
                wb.sheetnames,
                [
                    "Extracted Data",
                    "Validation Errors",
                    "Duplicate Records",
                    "Processing Summary",
                ],
            )
            self.assertEqual(wb["Extracted Data"].max_row, 3)  # header + 2 docs
            self.assertGreaterEqual(wb["Duplicate Records"].max_row, 2)
            self.assertEqual(len(wb["Processing Summary"]._charts), 1)

    def test_fastapi_health_process_and_excel_download(self) -> None:
        client = TestClient(app)
        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        upload_content = (
            b"INVOICE INV-2026-888\nVendor: Test Vendor\nDate: 2026-12-22\n"
            b"Email: ap@vendor.example\nPhone: +1 415 555 0100\nAmount Due: USD 450.00"
        )
        res = client.post(
            "/api/process",
            files=[("files", ("invoice.txt", upload_content, "text/plain"))],
            data={
                "enable_ocr": "false",
                "use_offline_fallback": "true",
                "persist_to_db": "false",
            },
        )
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        batch_id = payload["batch_id"]
        self.assertEqual(payload["kpis"]["successful_extractions"], 1)
        self.assertEqual(payload["records"][0]["category"], "Invoices")

        dl = client.get(f"/api/reports/{batch_id}/excel")
        self.assertEqual(dl.status_code, 200)
        self.assertTrue(dl.content.startswith(b"PK\x03\x04"))

        hist = client.get("/api/history")
        self.assertEqual(hist.status_code, 200)
        self.assertGreaterEqual(len(hist.json()["items"]), 1)


if __name__ == "__main__":
    unittest.main()
