"""
tests/test_extraction_ocr.py
----------------------------
Unit & integration tests for Module 2 (`ocr_processor.py` & `pdf_extractor.py`).

Generates clean digital PDFs, scanned image-based PDFs, mixed PDFs, DOCX files
with paragraphs & tables, TXT files, and PNG/JPEG images on the fly in memory.

Run with:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import unittest

import docx
import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont

from document_loader import load_document, load_documents_batch
from ocr_processor import (
    create_searchable_pdf,
    get_ocr_capabilities,
    is_tesseract_available,
    preprocess_image,
)
from pdf_extractor import extract_document_text, extract_text_batch, normalize_text


class FakeUploadedFile(io.BytesIO):
    def __init__(self, name: str, data: bytes) -> None:
        super().__init__(data)
        self.name = name


def _render_text_image(lines: list[str], fmt: str = "PNG") -> bytes:
    """Create a crisp high-contrast image containing readable text for OCR."""
    img = Image.new("RGB", (1400, 420), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except OSError:
        font = ImageFont.load_default()

    y = 50
    for line in lines:
        draw.text((60, y), line, fill=(0, 0, 0), font=font)
        y += 80

    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_digital_pdf(pages_text: list[str]) -> bytes:
    """Create a PDF with real selectable text."""
    doc = fitz.open()
    for text in pages_text:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _make_scanned_pdf(lines: list[str]) -> bytes:
    """Create an image-only (scanned) PDF containing no selectable text."""
    png_bytes = _render_text_image(lines, fmt="PNG")
    doc = fitz.open()
    page = doc.new_page(width=700, height=300)
    page.insert_image(page.rect, stream=png_bytes)
    data = doc.tobytes()
    doc.close()
    return data


def _make_mixed_pdf() -> bytes:
    """Create a 2-page PDF: page 1 digital text, page 2 scanned image."""
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text(
        (72, 72),
        "Digital Page One: Acme Analytics Invoice INV-9001 dated 2026-12-22.",
        fontsize=12,
    )
    png_bytes = _render_text_image(
        ["Scanned Page Two: Contact billing@acme.com", "Reference: REF-4455"],
        fmt="PNG",
    )
    p2 = doc.new_page(width=700, height=300)
    p2.insert_image(p2.rect, stream=png_bytes)
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_with_table() -> bytes:
    """Create a DOCX containing both paragraphs and a table."""
    document = docx.Document()
    document.add_heading("Service Agreement", level=1)
    document.add_paragraph("Prepared for Iota Analytics Pvt Ltd.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Reference"
    table.cell(0, 1).text = "CNT-2026-07"
    table.cell(1, 0).text = "Email"
    table.cell(1, 1).text = "contracts@iota.example"
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


class TestExtractionAndOCR(unittest.TestCase):
    def test_normalize_text(self) -> None:
        raw = "Hello   \r\n\r\n\r\n\r\nWorld\x00  \rLine 3"
        self.assertEqual(normalize_text(raw), "Hello\n\nWorld\nLine 3")

    def test_ocr_capabilities_reports_structure(self) -> None:
        caps = get_ocr_capabilities()
        self.assertIn("tesseract_available", caps)
        self.assertIn("ocrmypdf_available", caps)

    def test_extract_digital_pdf(self) -> None:
        pdf_bytes = _make_digital_pdf(
            ["Invoice INV-1001 from Alpha Corp. Total Amount USD 1250.00. Email: ar@alpha.example"]
        )
        loaded = load_document(FakeUploadedFile("digital_invoice.pdf", pdf_bytes))
        result = extract_document_text(loaded)

        self.assertEqual(result.extraction_status, "success")
        self.assertEqual(result.extraction_method, "direct_pdf")
        self.assertFalse(result.is_scanned)
        self.assertFalse(result.ocr_used)
        self.assertIn("INV-1001", result.full_text)
        self.assertIn("ar@alpha.example", result.full_text)

    def test_extract_docx_paragraphs_and_tables(self) -> None:
        loaded = load_document(FakeUploadedFile("agreement.docx", _make_docx_with_table()))
        result = extract_document_text(loaded)

        self.assertEqual(result.extraction_status, "success")
        self.assertEqual(result.extraction_method, "docx")
        self.assertIn("Iota Analytics", result.full_text)
        self.assertIn("Reference | CNT-2026-07", result.full_text)
        self.assertIn("contracts@iota.example", result.full_text)

    def test_extract_txt_with_utf8_bom(self) -> None:
        payload = "\ufeffSummary Note\r\nContact: team@example.org".encode("utf-8")
        loaded = load_document(FakeUploadedFile("note.txt", payload))
        result = extract_document_text(loaded)

        self.assertEqual(result.extraction_status, "success")
        self.assertEqual(result.extraction_method, "txt")
        self.assertIn("Summary Note", result.full_text)
        self.assertIn("team@example.org", result.full_text)

    def test_preprocess_image_converts_rgba_and_upscales(self) -> None:
        img = Image.new("RGBA", (400, 120), (255, 255, 255, 128))
        processed = preprocess_image(img, upscale_min_width=1000)
        self.assertEqual(processed.mode, "L")
        self.assertGreaterEqual(processed.size[0], 900)

    @unittest.skipUnless(is_tesseract_available(), "Tesseract OCR not installed")
    def test_extract_image_ocr(self) -> None:
        png_bytes = _render_text_image(
            ["INVOICE INV-7788", "Email: billing@example.com"],
            fmt="PNG",
        )
        loaded = load_document(FakeUploadedFile("scan.png", png_bytes))
        result = extract_document_text(loaded)

        self.assertEqual(result.extraction_status, "success")
        self.assertEqual(result.extraction_method, "ocr_image")
        self.assertTrue(result.ocr_used)
        self.assertIsNotNone(result.ocr_confidence)
        self.assertIn("7788", result.full_text)
        self.assertIn("billing", result.full_text.lower())

    @unittest.skipUnless(is_tesseract_available(), "Tesseract OCR not installed")
    def test_extract_scanned_pdf_triggers_ocr(self) -> None:
        scanned_pdf = _make_scanned_pdf(
            ["SCANNED CONTRACT CNT-5511", "Acme Solutions Pvt Ltd"]
        )
        loaded = load_document(FakeUploadedFile("scanned.pdf", scanned_pdf))
        result = extract_document_text(loaded)

        self.assertEqual(result.extraction_status, "success")
        self.assertEqual(result.extraction_method, "ocr_pdf")
        self.assertTrue(result.is_scanned)
        self.assertTrue(result.ocr_used)
        self.assertIn("5511", result.full_text)

    @unittest.skipUnless(is_tesseract_available(), "Tesseract OCR not installed")
    def test_extract_mixed_pdf_combines_direct_and_ocr(self) -> None:
        mixed_pdf = _make_mixed_pdf()
        loaded = load_document(FakeUploadedFile("mixed.pdf", mixed_pdf))
        result = extract_document_text(loaded)

        self.assertEqual(result.extraction_status, "success")
        self.assertEqual(result.extraction_method, "mixed_pdf")
        self.assertEqual(result.page_count, 2)
        self.assertFalse(result.is_scanned)
        self.assertTrue(result.ocr_used)
        self.assertEqual(result.pages[0].method, "direct_pdf")
        self.assertEqual(result.pages[1].method, "ocr_pdf")
        self.assertIn("INV-9001", result.full_text)
        self.assertIn("4455", result.full_text)

    def test_batch_extraction_and_searchable_pdf_graceful_fallback(self) -> None:
        batch = load_documents_batch(
            [
                FakeUploadedFile("a.txt", b"Plain document content."),
                FakeUploadedFile("b.pdf", _make_digital_pdf(["Hello digital PDF world " * 5])),
            ]
        )
        extracted = extract_text_batch(batch.loaded)
        self.assertEqual(len(extracted), 2)
        self.assertTrue(all(r.extraction_status == "success" for r in extracted))

        # When ocrmypdf isn't installed, must degrade gracefully without crashing
        searchable = create_searchable_pdf(
            _make_digital_pdf(["Test"]),
            output_path="outputs/_test_searchable.pdf",
        )
        self.assertIsInstance(searchable.created, bool)
        self.assertTrue(bool(searchable.message))


if __name__ == "__main__":
    unittest.main()
