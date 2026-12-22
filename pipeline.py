"""pipeline.py — End-to-end OOP Façade connecting Modules 1 through 6."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from config import CONFIG, get_logger
from data_validator import DataValidator, DuplicateRecordInfo, ProcessedDocumentRecord, ValidationIssue
from database import MySQLRepository
from document_classifier import ALLOWED_CATEGORIES, DocumentClassifier
from document_loader import DocumentLoader, RejectedDocument
from excel_report import ExcelReportBuilder
from openai_extractor import AIExtractionResult, ExtractedFields, OpenAIExtractor
from pdf_extractor import DocumentExtractor, ExtractedDocument

logger = get_logger(__name__)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s().\-]{6,18}\d)")
_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
    re.I,
)
_PAGE_MARKER_RE = re.compile(r"^---\s*Page\s+\d+\s*---$", re.I)
_URL_RE = re.compile(r"\b(?:https?://)?(?:www\.)?(?:linkedin\.com/in/|github\.com/)[A-Za-z0-9_.\-/]+", re.I)
_INV_RE = re.compile(r"\b(INV[-_/]?\d{3,}[A-Z0-9\-]*)\b", re.I)
_REF_RE = re.compile(r"\b((?:REF|CNT|PO|CASE|LEG|RPT)[-_/]?\d{2,}[A-Z0-9\-]*)\b", re.I)
_AMT_RE = re.compile(r"\b(?:USD|INR|EUR|GBP|\$|₹)\s?[\d,]+(?:\.\d{2})?\b", re.I)
_LABEL_RE = re.compile(r"^\s*(?:from|to|bill to|vendor|client|candidate|name|prepared for|party\s*[ab]?)\s*[:\-]\s*(.+?)\s*$", re.I)


def has_valid_openai_key() -> bool:
    key = (CONFIG.openai_api_key or "").strip()
    return bool(key) and not key.startswith("your_openai_api_key")


def _dedupe(items: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for item in items:
        clean = item.strip()
        if clean:
            seen.setdefault(clean.casefold(), clean)
    return list(seen.values())


def extract_fields_offline_fallback(doc: ExtractedDocument) -> AIExtractionResult:
    """Regex fallback used ONLY when OpenAI API is unconfigured and fallback is enabled."""
    if doc.extraction_status != "success" or not doc.full_text.strip():
        return AIExtractionResult(doc.document_id, "skipped", error_code="NO_TEXT_AVAILABLE", error_message="No text found.")

    text = doc.full_text
    emails = _dedupe(_EMAIL_RE.findall(text) + [e.strip(".,;:()") for e in re.findall(r"\S+@@\S+", text)])
    phones = _dedupe([p for p in _PHONE_RE.findall(text) if 7 <= len(re.sub(r"\D", "", p)) <= 15])
    inv = _INV_RE.findall(text)
    amounts = _dedupe(_AMT_RE.findall(text))
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not _PAGE_MARKER_RE.match(ln.strip())]

    names = _dedupe([m.group(1).split("|")[0].strip() for ln in lines if (m := _LABEL_RE.match(ln)) and 2 <= len(m.group(1).strip()) <= 80])
    # Fallback for resumes/letters where the first line is a standalone name (e.g., "MEHAK" or "Alex Rivera")
    if not names and lines:
        first = lines[0]
        if re.match(r"^[A-Za-z][A-Za-z .'\-]{1,40}$", first) and not any(
            kw in first.lower() for kw in ("invoice", "contract", "agreement", "legal", "notice", "report", "summary", "resume", "curriculum")
        ):
            names = [first.title() if first.isupper() else first]

    urls = _dedupe(_URL_RE.findall(text))
    key_info = {
        k: v
        for k, v in (
            ("detected_amounts", ", ".join(amounts[:4])),
            ("invoice_number", inv[0].upper() if inv else ""),
            ("profiles", ", ".join(urls[:3])),
        )
        if v
    }

    doc_type = "Resume" if any(kw in text.lower() for kw in ("summary", "experience", "education", "skills", "certifications")) else (lines[0][:60] if lines else None)
    summary = " ".join(lines[:3])[:240] or None

    return AIExtractionResult(
        doc.document_id, "offline_fallback",
        ExtractedFields(
            document_type=doc_type, names=names, emails=emails, phone_numbers=phones,
            important_dates=_dedupe(_DATE_RE.findall(text))[:8], reference_numbers=_dedupe([r.upper() for r in _REF_RE.findall(text)]),
            invoice_number=inv[0].upper() if inv else None, key_information=key_info, summary=summary,
        ),
        model_used="regex-fallback",
    )


@dataclass
class PipelineBatchResult:
    batch_id: str
    created_at: str
    records: list[ProcessedDocumentRecord] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)
    duplicates: list[DuplicateRecordInfo] = field(default_factory=list)
    rejected: list[RejectedDocument] = field(default_factory=list)
    report_path: str | None = None
    db_result: dict[str, Any] = field(default_factory=dict)
    mode_used: str = "openai"

    def kpis(self) -> dict[str, Any]:
        n = len(self.records)
        return {
            "total_submitted": n + len(self.rejected),
            "accepted": n,
            "rejected": len(self.rejected),
            "successful_extractions": sum(1 for r in self.records if r.extraction_status == "success"),
            "failed_extractions": sum(1 for r in self.records if r.extraction_status == "failed") + len(self.rejected),
            "valid_count": sum(1 for r in self.records if r.validation_status == "Valid"),
            "needs_review_count": sum(1 for r in self.records if r.needs_manual_review),
            "duplicate_count": len(self.duplicates),
            "ocr_used_count": sum(1 for r in self.records if r.ocr_used),
            "validation_issue_count": len(self.issues),
            "average_confidence": round(sum(r.confidence_score for r in self.records) / n, 1) if n else 0.0,
            "total_tokens": sum(r.total_tokens for r in self.records),
        }

    def to_api_dict(self) -> dict[str, Any]:
        cat_counts = Counter(r.category for r in self.records)
        method_counts = Counter(r.extraction_method for r in self.records)
        return {
            "batch_id": self.batch_id,
            "created_at": self.created_at,
            "mode_used": self.mode_used,
            "kpis": self.kpis(),
            "category_breakdown": [{"category": c, "count": cat_counts.get(c, 0)} for c in ALLOWED_CATEGORIES],
            "method_breakdown": [{"method": m, "count": c} for m, c in sorted(method_counts.items())],
            "records": [r.to_dict() for r in self.records],
            "issues": [i.to_dict() for i in self.issues],
            "duplicates": [d.to_dict() for d in self.duplicates],
            "rejected": [rej.to_dict() for rej in self.rejected],
            "report_filename": Path(self.report_path).name if self.report_path else None,
            "db_result": self.db_result,
        }


class DocumentPipeline:
    """Façade orchestrating Load -> Extract/OCR -> AI -> Classify -> Validate -> DB -> Excel."""

    def __init__(self, repo: MySQLRepository | None = None) -> None:
        self.loader = DocumentLoader()
        self.extractor = DocumentExtractor()
        self.ai_extractor = OpenAIExtractor()
        self.classifier = DocumentClassifier()
        self.validator = DataValidator()
        self.repo = repo or MySQLRepository()

    def run(
        self, sources: Sequence[Any], *, enable_ocr: bool = True, use_offline_fallback: bool = True,
        persist_to_db: bool = True, output_excel_path: str | Path | None = None,
        openai_client: Any | None = None, repo: MySQLRepository | None = None,
    ) -> PipelineBatchResult:
        repository = repo or self.repo
        batch_id = f"BATCH-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6].upper()}"
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        # 1. Load & 2. Extract/OCR
        loaded = self.loader.load_batch(
            sources,
            persist_to_disk=True,
            existing_hashes=repository.get_existing_hashes() if persist_to_db else {},
        )
        extracted = self.extractor.extract_batch(loaded.loaded, enable_ocr=enable_ocr)

        # 3. AI Extraction & 4. Classification
        use_openai = openai_client is not None or has_valid_openai_key()
        if use_openai:
            mode = "openai"
            client = openai_client or self.ai_extractor.build_client()
            ai_list = self.ai_extractor.extract_batch(extracted, client=client)
            if use_offline_fallback:
                ai_list = [
                    extract_fields_offline_fallback(doc) if res.status == "failed" else res
                    for doc, res in zip(extracted, ai_list)
                ]
            ai_map = {a.document_id: a for a in ai_list}
            cls_list = self.classifier.classify_batch(extracted, ai_extractions=ai_map, client=client, fallback_to_rules=use_offline_fallback)
        elif use_offline_fallback:
            mode = "offline_fallback"
            ai_list = [extract_fields_offline_fallback(d) for d in extracted]
            ai_map = {a.document_id: a for a in ai_list}
            cls_list = [self.classifier.classify_with_rules(d, ai_extraction=ai_map.get(d.document_id)) for d in extracted]
        else:
            mode = "openai"
            ai_list = self.ai_extractor.extract_batch(extracted)
            ai_map = {a.document_id: a for a in ai_list}
            cls_list = self.classifier.classify_batch(extracted, ai_extractions=ai_map)

        # 5. Validate, 6. Persist to MySQL, 7. Generate Excel
        records, issues, dups = self.validator.validate_batch(
            extracted, ai_map, {c.document_id: c for c in cls_list}, processed_at=created_at
        )
        db_result = (
            repository.save_batch_results(batch_id, records, created_at=created_at)
            if persist_to_db else {"saved": False, "reason": "Skipped by user setting.", "rows_inserted": 0}
        )
        excel_path = Path(output_excel_path) if output_excel_path else CONFIG.output_dir / f"{batch_id}.xlsx"
        saved_path = ExcelReportBuilder(records, issues, dups, loaded.rejected, batch_id).save(excel_path)

        result = PipelineBatchResult(batch_id, created_at, records, issues, dups, loaded.rejected, str(saved_path), db_result, mode)
        logger.info("Pipeline complete batch_id=%s mode=%s kpis=%s", batch_id, mode, result.kpis())
        return result


# Convenience alias
process_documents_batch = DocumentPipeline().run
