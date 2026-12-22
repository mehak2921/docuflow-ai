"""data_validator.py — Module 5: Regex QA, missing fields & duplicate detection (OOP)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from config import get_logger
from document_classifier import ClassificationResult, DocumentCategory
from openai_extractor import AIExtractionResult
from pdf_extractor import ExtractedDocument

logger = get_logger(__name__)

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
PHONE_CHARS_RE = re.compile(r"^[+]?[\d\s().\-/]+$")


@dataclass
class ValidationIssue:
    document_id: str
    filename: str
    severity: str  # "ERROR" | "WARNING"
    error_code: str
    field_name: str
    message: str
    review_action: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DuplicateRecordInfo:
    document_id: str
    filename: str
    duplicate_type: str  # "Duplicate File" | "Duplicate Record"
    duplicate_of_id: str
    match_basis: str
    sha256_prefix: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProcessedDocumentRecord:
    document_id: str
    filename: str
    doc_format: str
    sha256_hash: str
    extraction_method: str
    extraction_status: str
    page_count: int
    char_count: int
    word_count: int
    is_scanned: bool
    ocr_used: bool
    ocr_confidence: float | None
    ai_status: str
    model_used: str | None
    total_tokens: int
    category: str
    classification_confidence: float
    classification_method: str
    classification_reasoning: str | None
    document_type: str | None
    names: list[str]
    emails: list[str]
    phone_numbers: list[str]
    important_dates: list[str]
    reference_numbers: list[str]
    invoice_number: str | None
    key_information: dict[str, Any]
    summary: str | None
    confidence_score: float
    validation_status: str  # "Valid" | "Needs Review" | "Invalid" | "Failed"
    duplicate_status: str   # "Unique" | "Duplicate File" | "Duplicate Record"
    duplicate_of_id: str | None
    needs_manual_review: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    grounding_warnings: list[str] = field(default_factory=list)
    error_message: str | None = None
    processed_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Data-driven completeness rules: category -> [(field_check, severity, code, field, message, action)]
_REQUIRED_RULES: dict[str, list[tuple[str, str, str, str, str, str]]] = {
    DocumentCategory.INVOICES.value: [
        ("invoice_number", "ERROR", "MISSING_INVOICE_NUMBER", "invoice_number", "Invoice is missing an invoice number.", "Verify invoice header manually."),
        ("important_dates", "WARNING", "MISSING_DATE", "important_dates", "No invoice or due date was extracted.", "Check document date fields."),
        ("names", "WARNING", "MISSING_PARTY_NAME", "names", "No vendor or customer name was extracted.", "Confirm sender/recipient details."),
    ],
    DocumentCategory.RESUMES.value: [
        ("names", "WARNING", "MISSING_CANDIDATE_NAME", "names", "Candidate name could not be extracted.", "Confirm candidate name."),
        ("contact", "ERROR", "MISSING_CONTACT_INFO", "emails/phone_numbers", "Resume has neither email nor phone.", "Locate candidate contact details."),
    ],
    DocumentCategory.CONTRACTS.value: [
        ("names", "WARNING", "MISSING_PARTY_NAME", "names", "Contract is missing party names.", "Identify involved parties."),
        ("important_dates", "WARNING", "MISSING_DATE", "important_dates", "Contract is missing effective dates.", "Verify dates manually."),
    ],
    DocumentCategory.LEGAL_NOTICES.value: [
        ("names", "WARNING", "MISSING_PARTY_NAME", "names", "Legal notice is missing party names.", "Identify involved parties."),
        ("important_dates", "WARNING", "MISSING_DATE", "important_dates", "Legal notice is missing notice dates.", "Verify dates manually."),
    ],
}


class DataValidator:
    """Validates extracted fields, scores QA confidence, and detects duplicates."""

    def __init__(self, min_ocr_conf: float = 65.0, min_cls_conf: float = 0.70) -> None:
        self.min_ocr_conf = min_ocr_conf
        self.min_cls_conf = min_cls_conf

    @staticmethod
    def is_valid_email(email: str) -> bool:
        clean = (email or "").strip()
        return bool(clean and len(clean) <= 254 and EMAIL_RE.match(clean))

    @staticmethod
    def is_valid_phone(phone: str) -> bool:
        clean = (phone or "").strip()
        if not clean or not PHONE_CHARS_RE.match(clean):
            return False
        return 7 <= len(re.sub(r"\D", "", clean)) <= 15

    @staticmethod
    def build_fingerprint(
        category: str, invoice_number: str | None, names: list[str],
        emails: list[str], important_dates: list[str], reference_numbers: list[str],
    ) -> tuple[str | None, str]:
        norm = lambda v: re.sub(r"[^a-z0-9]", "", (v or "").lower())
        if invoice_number and norm(invoice_number):
            return hashlib.sha1(f"inv:{norm(invoice_number)}".encode()).hexdigest()[:16], f"invoice_number ({invoice_number})"
        if reference_numbers and norm(reference_numbers[0]):
            return hashlib.sha1(f"ref:{norm(category)}:{norm(reference_numbers[0])}".encode()).hexdigest()[:16], f"reference_number ({reference_numbers[0]})"
        if names and (emails or important_dates):
            anchor = emails[0] if emails else important_dates[0]
            return hashlib.sha1(f"id:{norm(category)}:{norm(names[0])}:{norm(anchor)}".encode()).hexdigest()[:16], "category + name + email/date"
        return None, ""

    @staticmethod
    def _check_missing(doc_id: str, filename: str, category: str, ai_res: AIExtractionResult) -> list[ValidationIssue]:
        if ai_res.status not in ("success", "offline_fallback"):
            return []
        f = ai_res.fields
        rules = _REQUIRED_RULES.get(category)
        if not rules:
            if not f.names and not f.summary:
                return [ValidationIssue(doc_id, filename, "WARNING", "LOW_FIELD_COVERAGE", "names/summary", "Few structured fields extracted.", "Inspect text manually.")]
            return []

        present = {
            "invoice_number": bool(f.invoice_number),
            "important_dates": bool(f.important_dates),
            "names": bool(f.names),
            "contact": bool(f.emails or f.phone_numbers),
        }
        return [
            ValidationIssue(doc_id, filename, sev, code, fld, msg, act)
            for key, sev, code, fld, msg, act in rules if not present[key]
        ]

    @staticmethod
    def _score(ext: ExtractedDocument, ai_res: AIExtractionResult, cls_res: ClassificationResult, issues: list[ValidationIssue]) -> float:
        if ext.extraction_status == "failed":
            return 0.0
        ocr_score = ext.ocr_confidence if ext.ocr_used and ext.ocr_confidence is not None else 95.0
        cls_score = cls_res.confidence * 100.0 if cls_res.method in ("openai", "rule_fallback") else 50.0
        score = 0.45 * ocr_score + 0.55 * cls_score
        score -= sum(18.0 if i.severity == "ERROR" else 7.0 for i in issues)
        if ai_res.status == "failed":
            score -= 20.0
        score -= 8.0 * len(ai_res.grounding_warnings)
        return round(max(0.0, min(100.0, score)), 1)

    def _check_duplicates(
        self, ext: ExtractedDocument, ai_res: AIExtractionResult, cls_res: ClassificationResult,
        seen_fps: dict[str, str] | None,
    ) -> tuple[str, str | None, DuplicateRecordInfo | None, ValidationIssue | None]:
        doc_id, name = ext.document_id, ext.original_filename
        if ext.is_duplicate and ext.duplicate_of_id:
            info = DuplicateRecordInfo(doc_id, name, "Duplicate File", ext.duplicate_of_id, "Exact SHA-256 file hash match", ext.sha256_hash[:12])
            issue = ValidationIssue(doc_id, name, "WARNING", "DUPLICATE_FILE", "sha256_hash", f"Exact duplicate of {ext.duplicate_of_id}.", "Archive duplicate submission.")
            return "Duplicate File", ext.duplicate_of_id, info, issue

        if seen_fps is not None and ai_res.status in ("success", "offline_fallback"):
            f = ai_res.fields
            fp, basis = self.build_fingerprint(cls_res.category, f.invoice_number, f.names, f.emails, f.important_dates, f.reference_numbers)
            if fp and fp in seen_fps:
                orig = seen_fps[fp]
                info = DuplicateRecordInfo(doc_id, name, "Duplicate Record", orig, f"Matching business key: {basis}", ext.sha256_hash[:12])
                issue = ValidationIssue(doc_id, name, "WARNING", "DUPLICATE_RECORD", "record_fingerprint", f"Possible duplicate of {orig} ({basis}).", "Compare both documents.")
                return "Duplicate Record", orig, info, issue
            if fp:
                seen_fps[fp] = doc_id
        return "Unique", None, None, None

    def validate(
        self, extracted: ExtractedDocument, ai_res: AIExtractionResult, classification: ClassificationResult,
        *, seen_record_fingerprints: dict[str, str] | None = None, processed_at: str | None = None,
    ) -> tuple[ProcessedDocumentRecord, DuplicateRecordInfo | None]:
        doc_id, name, f = extracted.document_id, extracted.original_filename, ai_res.fields
        issues: list[ValidationIssue] = []

        if extracted.extraction_status == "failed":
            issues.append(ValidationIssue(doc_id, name, "ERROR", extracted.error_code or "EXTRACTION_FAILED", "document", extracted.error_message or "Text extraction failed.", "Inspect file or re-scan."))
        elif extracted.extraction_status == "empty":
            issues.append(ValidationIssue(doc_id, name, "ERROR", "EMPTY_TEXT", "document", "No readable text found.", "Check if scan is blank or blurry."))

        if extracted.ocr_used and extracted.ocr_confidence is not None and extracted.ocr_confidence < self.min_ocr_conf:
            issues.append(ValidationIssue(doc_id, name, "WARNING", "LOW_OCR_CONFIDENCE", "ocr_confidence", f"Low OCR confidence ({extracted.ocr_confidence:.1f}%).", "Compare against original scan."))
        if ai_res.status == "failed":
            issues.append(ValidationIssue(doc_id, name, "ERROR", ai_res.error_code or "AI_EXTRACTION_FAILED", "ai_extraction", ai_res.error_message or "AI extraction failed.", "Retry when API is available."))

        issues.extend(
            ValidationIssue(doc_id, name, "ERROR", "INVALID_EMAIL_FORMAT", "emails", f"Invalid email: '{e}'.", "Fix typo from source document.")
            for e in f.emails if not self.is_valid_email(e)
        )
        issues.extend(
            ValidationIssue(doc_id, name, "ERROR", "INVALID_PHONE_FORMAT", "phone_numbers", f"Invalid phone: '{p}'.", "Verify phone digits.")
            for p in f.phone_numbers if not self.is_valid_phone(p)
        )
        issues.extend(self._check_missing(doc_id, name, classification.category, ai_res))
        issues.extend(
            ValidationIssue(doc_id, name, "WARNING", w.upper(), "ai_grounding", "Extracted identifier not found verbatim in source text.", "Verify value manually.")
            for w in ai_res.grounding_warnings
        )
        if extracted.extraction_status == "success" and classification.confidence < self.min_cls_conf:
            issues.append(ValidationIssue(doc_id, name, "WARNING", "LOW_CLASSIFICATION_CONFIDENCE", "category", f"Low classification confidence ({classification.confidence:.2f}).", "Confirm category."))

        dup_status, dup_of, dup_info, dup_issue = self._check_duplicates(extracted, ai_res, classification, seen_record_fingerprints)
        if dup_issue:
            issues.append(dup_issue)

        has_err = any(i.severity == "ERROR" for i in issues)
        has_warn = any(i.severity == "WARNING" for i in issues)
        if extracted.extraction_status == "failed":
            status = "Failed"
        elif has_err:
            status = "Invalid"
        elif has_warn or classification.needs_review or dup_status != "Unique":
            status = "Needs Review"
        else:
            status = "Valid"

        score = self._score(extracted, ai_res, classification, issues)
        record = ProcessedDocumentRecord(
            doc_id, name, extracted.doc_format, extracted.sha256_hash, extracted.extraction_method,
            extracted.extraction_status, extracted.page_count, extracted.char_count, extracted.word_count,
            extracted.is_scanned, extracted.ocr_used, extracted.ocr_confidence,
            ai_res.status, ai_res.model_used, ai_res.total_tokens,
            classification.category, classification.confidence, classification.method, classification.reasoning,
            f.document_type, f.names, f.emails, f.phone_numbers, f.important_dates, f.reference_numbers,
            f.invoice_number, f.key_information, f.summary,
            score, status, dup_status, dup_of, status != "Valid",
            issues, list(ai_res.grounding_warnings), extracted.error_message or ai_res.error_message, processed_at,
        )
        logger.info("Validated document_id=%s status=%s duplicate=%s confidence=%.1f", doc_id, status, dup_status, score)
        return record, dup_info

    def validate_batch(
        self, extracted_docs: list[ExtractedDocument], ai_results: dict[str, AIExtractionResult],
        classifications: dict[str, ClassificationResult], *, processed_at: str | None = None,
    ) -> tuple[list[ProcessedDocumentRecord], list[ValidationIssue], list[DuplicateRecordInfo]]:
        records, issues, dups = [], [], []
        seen_fps: dict[str, str] = {}
        for doc in extracted_docs:
            rec, dup = self.validate(doc, ai_results[doc.document_id], classifications[doc.document_id], seen_record_fingerprints=seen_fps, processed_at=processed_at)
            records.append(rec)
            issues.extend(rec.issues)
            if dup:
                dups.append(dup)
        logger.info("Batch validation complete total=%d issues=%d duplicates=%d", len(records), len(issues), len(dups))
        return records, issues, dups


# Convenience aliases
_DEFAULT_VALIDATOR = DataValidator()
validate_email = DataValidator.is_valid_email
validate_phone = DataValidator.is_valid_phone
build_record_fingerprint = DataValidator.build_fingerprint
validate_single_document = _DEFAULT_VALIDATOR.validate
validate_batch = _DEFAULT_VALIDATOR.validate_batch
