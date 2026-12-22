"""
tests/test_document_loader.py
-----------------------------
Unit tests for Module 1 (`document_loader.py`).

Run with:
    python -m unittest discover -s tests -v
or (after installing pytest):
    pytest -v
"""

from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from document_loader import (
    DocumentFormat,
    DocumentValidationError,
    JPEG_SIGNATURE,
    PNG_SIGNATURE,
    load_directory,
    load_document,
    load_documents_batch,
    sanitize_filename,
)


def _make_valid_docx_bytes(text: str = "Sample contract text") -> bytes:
    """Build a minimal valid DOCX archive in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", f"<document>{text}</document>")
    return buf.getvalue()


class FakeUploadedFile(io.BytesIO):
    """Mimics Streamlit's `UploadedFile` interface for unit testing."""

    def __init__(self, name: str, data: bytes) -> None:
        super().__init__(data)
        self.name = name


class TestDocumentLoader(unittest.TestCase):
    def test_sanitize_filename_blocks_path_traversal(self) -> None:
        self.assertEqual(sanitize_filename("../../secret/invoice 1.pdf"), "invoice_1.pdf")
        self.assertEqual(sanitize_filename(r"C:\Temp\my:file?.docx"), "my_file_.docx")

    def test_load_valid_formats_in_memory(self) -> None:
        cases = [
            ("invoice.pdf", b"%PDF-1.7\n%sample", DocumentFormat.PDF),
            ("contract.docx", _make_valid_docx_bytes(), DocumentFormat.DOCX),
            ("notes.txt", "Hello world".encode("utf-8"), DocumentFormat.TXT),
            ("scan.png", PNG_SIGNATURE + b"\x00\x00\x00\rIHDR", DocumentFormat.IMAGE),
            ("receipt.JPG", JPEG_SIGNATURE + b"\xe0\x00\x10JFIF", DocumentFormat.IMAGE),
        ]
        for filename, payload, expected_format in cases:
            with self.subTest(filename=filename):
                doc = load_document(FakeUploadedFile(filename, payload))
                self.assertEqual(doc.doc_format, expected_format)
                self.assertEqual(doc.size_bytes, len(payload))
                self.assertTrue(doc.document_id.startswith("DOC-"))
                self.assertEqual(len(doc.sha256_hash), 64)

    def test_rejects_unsupported_extension(self) -> None:
        with self.assertRaises(DocumentValidationError) as ctx:
            load_document(FakeUploadedFile("script.exe", b"MZ\x90\x00"))
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_FORMAT")

    def test_rejects_empty_file(self) -> None:
        with self.assertRaises(DocumentValidationError) as ctx:
            load_document(FakeUploadedFile("empty.pdf", b""))
        self.assertEqual(ctx.exception.code, "EMPTY_FILE")

    def test_rejects_oversized_file(self) -> None:
        payload = b"%PDF-1.4\n" + b"A" * 2048
        with self.assertRaises(DocumentValidationError) as ctx:
            load_document(FakeUploadedFile("big.pdf", payload), max_size_bytes=512)
        self.assertEqual(ctx.exception.code, "FILE_TOO_LARGE")

    def test_rejects_corrupted_or_disguised_files(self) -> None:
        bad_cases = [
            ("fake.pdf", b"not a pdf file", "INVALID_PDF"),
            ("fake.png", b"not a png file", "INVALID_PNG"),
            ("fake.jpg", b"not a jpeg file", "INVALID_JPEG"),
            ("fake.docx", b"not a zip file", "INVALID_DOCX"),
            ("binary.txt", b"hello\x00world", "BINARY_TXT"),
        ]
        for name, payload, expected_code in bad_cases:
            with self.subTest(name=name):
                with self.assertRaises(DocumentValidationError) as ctx:
                    load_document(FakeUploadedFile(name, payload))
                self.assertEqual(ctx.exception.code, expected_code)

    def test_batch_load_isolates_errors_and_flags_duplicates(self) -> None:
        uploads = [
            FakeUploadedFile("inv1.pdf", b"%PDF-1.7\ncontent-A"),
            FakeUploadedFile("inv1_copy.pdf", b"%PDF-1.7\ncontent-A"),
            FakeUploadedFile("bad.exe", b"MZ"),
            FakeUploadedFile("corrupt.pdf", b"broken"),
            FakeUploadedFile("note.txt", b"valid text"),
        ]
        result = load_documents_batch(uploads)

        self.assertEqual(result.total_submitted, 5)
        self.assertEqual(result.accepted_count, 3)
        self.assertEqual(result.rejected_count, 2)
        self.assertEqual(result.duplicate_count, 1)

        original, copy, note = result.loaded
        self.assertFalse(original.is_duplicate)
        self.assertTrue(copy.is_duplicate)
        self.assertEqual(copy.duplicate_of_id, original.document_id)
        self.assertFalse(note.is_duplicate)

    def test_batch_limit_enforced(self) -> None:
        uploads = [
            FakeUploadedFile(f"file_{i}.txt", f"text {i}".encode())
            for i in range(4)
        ]
        result = load_documents_batch(uploads, max_batch_files=2)
        self.assertEqual(result.accepted_count, 2)
        self.assertEqual(result.rejected_count, 2)
        self.assertEqual(result.rejected[0].error_code, "BATCH_LIMIT_EXCEEDED")

    def test_persist_to_disk_and_load_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "src"
            dst_dir = Path(tmp) / "uploads"
            src_dir.mkdir()
            (src_dir / "a.txt").write_text("Alpha", encoding="utf-8")
            (src_dir / "b.pdf").write_bytes(b"%PDF-1.4\nBeta")
            (src_dir / "c.zip").write_bytes(b"PK\x03\x04")

            result = load_directory(src_dir, persist_to_disk=True, target_dir=dst_dir)
            self.assertEqual(result.accepted_count, 2)
            self.assertEqual(result.rejected_count, 1)
            for doc in result.loaded:
                self.assertIsNotNone(doc.stored_path)
                self.assertTrue(Path(doc.stored_path).exists())


if __name__ == "__main__":
    unittest.main()
