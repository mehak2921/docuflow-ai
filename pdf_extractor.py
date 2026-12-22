"""pdf_extractor.py — Module 2A: Unified PDF/DOCX/TXT/Image extractor (OOP)."""

from __future__ import annotations

import io
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from config import CONFIG, get_logger
from document_loader import DocumentFormat, LoadedDocument
from ocr_processor import OCRError, OCRProcessor

logger = get_logger(__name__)

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None  # type: ignore[assignment]

try:
    import docx as python_docx
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph
except ImportError:  # pragma: no cover
    python_docx = None  # type: ignore[assignment]


class TextExtractionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class PageExtraction:
    page_number: int
    text: str
    method: str
    char_count: int
    ocr_confidence: float | None = None
    was_scanned: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k != "text"}


@dataclass
class ExtractedDocument:
    document_id: str
    original_filename: str
    doc_format: str
    sha256_hash: str
    full_text: str = field(repr=False)
    extraction_method: str
    extraction_status: str
    page_count: int = 0
    char_count: int = 0
    word_count: int = 0
    is_scanned: bool = False
    ocr_used: bool = False
    ocr_confidence: float | None = None
    pages: list[PageExtraction] = field(default_factory=list, repr=False)
    error_code: str | None = None
    error_message: str | None = None
    is_duplicate: bool = False
    duplicate_of_id: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("full_text", None)
        data.pop("pages", None)
        return data


class DocumentExtractor:
    """Extracts and normalizes text from PDF, DOCX, TXT, and image documents."""

    def __init__(self, ocr: OCRProcessor | None = None, min_text_chars: int | None = None) -> None:
        self.ocr = ocr or OCRProcessor()
        self.min_text_chars = min_text_chars if min_text_chars is not None else CONFIG.ocr_min_text_chars

    @staticmethod
    def normalize_text(text: str) -> str:
        if not text:
            return ""
        cleaned = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
        cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    def is_scanned(self, page_text: str, min_text_chars: int | None = None) -> bool:
        threshold = min_text_chars if min_text_chars is not None else self.min_text_chars
        return len("".join(page_text.split())) < threshold

    def _combine_pages(self, pages: list[PageExtraction]) -> str:
        if len(pages) == 1:
            return self.normalize_text(pages[0].text)
        return "\n\n".join(
            f"--- Page {p.page_number} ---\n{self.normalize_text(p.text)}"
            for p in pages if p.text.strip()
        ).strip()

    def extract_pdf(
        self, pdf_bytes: bytes, *, document_id: str | None = None, enable_ocr: bool = True,
        min_text_chars: int | None = None, ocr_dpi: int | None = None, ocr_language: str | None = None,
    ) -> tuple[str, list[PageExtraction], str, bool, bool, float | None]:
        if fitz is None:
            raise TextExtractionError("MISSING_PYMUPDF", "Install PyMuPDF to extract PDFs.")
        pages: list[PageExtraction] = []
        scanned_count = ocr_count = 0

        with fitz.open(stream=pdf_bytes, filetype="pdf") as pdf:
            if len(pdf) == 0:
                raise TextExtractionError("EMPTY_PDF", "PDF contains zero pages.")
            for idx, page in enumerate(pdf, start=1):
                direct = self.normalize_text(page.get_text("text") or "")
                scanned = self.is_scanned(direct, min_text_chars)
                scanned_count += int(scanned)

                if scanned and enable_ocr:
                    try:
                        ocr_res = self.ocr.extract_from_pdf_page(
                            page, page_number=idx, dpi=ocr_dpi, language=ocr_language, document_id=document_id
                        )
                        if len(ocr_res.text) >= len(direct):
                            pages.append(PageExtraction(idx, ocr_res.text, "ocr_pdf", len(ocr_res.text), ocr_res.confidence, True))
                            ocr_count += 1
                            continue
                    except OCRError as exc:
                        logger.warning("OCR fallback failed document_id=%s page=%d code=%s", document_id or "n/a", idx, exc.code)
                pages.append(PageExtraction(idx, direct, "direct_pdf", len(direct), None, scanned))

        method = "direct_pdf" if ocr_count == 0 else ("ocr_pdf" if ocr_count == len(pages) else "mixed_pdf")
        confs = [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
        avg_conf = round(sum(confs) / len(confs), 2) if confs else None
        return self._combine_pages(pages), pages, method, scanned_count == len(pages), ocr_count > 0, avg_conf

    def extract_docx(self, docx_bytes: bytes) -> tuple[str, list[PageExtraction]]:
        if python_docx is None:
            raise TextExtractionError("MISSING_PYTHON_DOCX", "Install python-docx to extract Word files.")
        doc = python_docx.Document(io.BytesIO(docx_bytes))
        blocks: list[str] = []
        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                if txt := Paragraph(child, doc).text.strip():
                    blocks.append(txt)
            elif isinstance(child, CT_Tbl):
                for row in Table(child, doc).rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        blocks.append(" | ".join(cells))
        text = self.normalize_text("\n".join(blocks))
        return text, [PageExtraction(1, text, "docx", len(text))]

    def extract_txt(self, txt_bytes: bytes) -> tuple[str, list[PageExtraction]]:
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                text = self.normalize_text(txt_bytes.decode(enc))
                return text, [PageExtraction(1, text, "txt", len(text))]
            except UnicodeDecodeError:
                continue
        raise TextExtractionError("TXT_DECODE_ERROR", "Unable to decode TXT content.")

    def extract_image(self, image_bytes: bytes, *, document_id: str | None = None, ocr_language: str | None = None):
        try:
            res = self.ocr.extract_from_image_bytes(image_bytes, page_number=1, language=ocr_language, document_id=document_id)
        except OCRError as exc:
            raise TextExtractionError(exc.code, exc.message) from exc
        text = self.normalize_text(res.text)
        return text, [PageExtraction(1, text, "ocr_image", len(text), res.confidence, True)], res.confidence

    def extract(
        self, doc: LoadedDocument, *, enable_ocr: bool = True, min_text_chars: int | None = None,
        ocr_dpi: int | None = None, ocr_language: str | None = None,
    ) -> ExtractedDocument:
        try:
            if doc.doc_format == DocumentFormat.PDF:
                text, pages, method, is_scanned, ocr_used, conf = self.extract_pdf(
                    doc.content_bytes, document_id=doc.document_id, enable_ocr=enable_ocr,
                    min_text_chars=min_text_chars, ocr_dpi=ocr_dpi, ocr_language=ocr_language,
                )
            elif doc.doc_format == DocumentFormat.DOCX:
                text, pages = self.extract_docx(doc.content_bytes)
                method, is_scanned, ocr_used, conf = "docx", False, False, None
            elif doc.doc_format == DocumentFormat.TXT:
                text, pages = self.extract_txt(doc.content_bytes)
                method, is_scanned, ocr_used, conf = "txt", False, False, None
            elif doc.doc_format == DocumentFormat.IMAGE:
                if not enable_ocr:
                    raise TextExtractionError("OCR_DISABLED", "OCR is disabled for image extraction.")
                text, pages, conf = self.extract_image(doc.content_bytes, document_id=doc.document_id, ocr_language=ocr_language)
                method, is_scanned, ocr_used = "ocr_image", True, True
            else:
                raise TextExtractionError("UNSUPPORTED_FORMAT", f"Unsupported format: {doc.doc_format}")

            status = "success" if text else "empty"
            logger.info("Extracted document_id=%s method=%s status=%s ocr=%s", doc.document_id, method, status, ocr_used)
            return ExtractedDocument(
                doc.document_id, doc.original_filename, doc.doc_format.value, doc.sha256_hash,
                text, method, status, len(pages), len(text), len(text.split()),
                is_scanned, ocr_used, conf, pages, is_duplicate=doc.is_duplicate, duplicate_of_id=doc.duplicate_of_id,
            )
        except Exception as exc:
            code = exc.code if isinstance(exc, TextExtractionError) else "UNEXPECTED_ERROR"
            msg = exc.message if isinstance(exc, TextExtractionError) else f"Extraction failed: {type(exc).__name__}"
            logger.warning("Extraction failed document_id=%s code=%s", doc.document_id, code)
            return ExtractedDocument(
                doc.document_id, doc.original_filename, doc.doc_format.value, doc.sha256_hash,
                "", "failed", "failed", error_code=code, error_message=msg,
                is_duplicate=doc.is_duplicate, duplicate_of_id=doc.duplicate_of_id,
            )

    def extract_batch(self, documents: Iterable[LoadedDocument], **kwargs: Any) -> list[ExtractedDocument]:
        results = [self.extract(d, **kwargs) for d in documents]
        ok = sum(1 for r in results if r.extraction_status == "success")
        logger.info("Batch extraction complete total=%d success=%d failed=%d", len(results), ok, len(results) - ok)
        return results


# Convenience aliases
_DEFAULT_EXTRACTOR = DocumentExtractor()
normalize_text = _DEFAULT_EXTRACTOR.normalize_text
is_page_likely_scanned = _DEFAULT_EXTRACTOR.is_scanned
extract_pdf = _DEFAULT_EXTRACTOR.extract_pdf
extract_docx = _DEFAULT_EXTRACTOR.extract_docx
extract_txt = _DEFAULT_EXTRACTOR.extract_txt
extract_image = _DEFAULT_EXTRACTOR.extract_image
extract_document_text = _DEFAULT_EXTRACTOR.extract
extract_text_batch = _DEFAULT_EXTRACTOR.extract_batch
