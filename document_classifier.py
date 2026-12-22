"""document_classifier.py — Module 4: 6-category document classification (OOP)."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Callable, Iterable

from config import get_logger
from openai_extractor import AIExtractionResult, OpenAIClientBase, OpenAIProcessingError
from pdf_extractor import ExtractedDocument

logger = get_logger(__name__)


class DocumentCategory(str, Enum):
    INVOICES = "Invoices"
    RESUMES = "Resumes"
    CONTRACTS = "Contracts"
    LEGAL_NOTICES = "Legal notices"
    REPORTS = "Reports"
    OTHER = "Other documents"


ALLOWED_CATEGORIES: tuple[str, ...] = tuple(c.value for c in DocumentCategory)

_CATEGORY_ALIASES: dict[str, DocumentCategory] = {
    "invoice": DocumentCategory.INVOICES, "bill": DocumentCategory.INVOICES, "receipt": DocumentCategory.INVOICES,
    "resume": DocumentCategory.RESUMES, "cv": DocumentCategory.RESUMES, "curriculum vitae": DocumentCategory.RESUMES,
    "contract": DocumentCategory.CONTRACTS, "agreement": DocumentCategory.CONTRACTS, "nda": DocumentCategory.CONTRACTS, "msa": DocumentCategory.CONTRACTS,
    "legal notice": DocumentCategory.LEGAL_NOTICES, "notice": DocumentCategory.LEGAL_NOTICES, "summons": DocumentCategory.LEGAL_NOTICES,
    "report": DocumentCategory.REPORTS, "analysis": DocumentCategory.REPORTS, "audit": DocumentCategory.REPORTS,
}

_RULE_KEYWORDS: dict[DocumentCategory, tuple[str, ...]] = {
    DocumentCategory.INVOICES: ("invoice", "bill to", "amount due", "subtotal", "tax invoice", "inv-", "payment terms"),
    DocumentCategory.RESUMES: ("curriculum vitae", "resume", "work experience", "experience", "education", "technical skills", "skills", "certifications", "linkedin", "github", "portfolio", "cgpa"),
    DocumentCategory.CONTRACTS: ("agreement", "parties agree", "terms and conditions", "effective date", "indemnification", "non-disclosure"),
    DocumentCategory.LEGAL_NOTICES: ("legal notice", "cease and desist", "hereby notified", "summons", "pursuant to", "demand letter", "attorney"),
    DocumentCategory.REPORTS: ("executive summary", "quarterly report", "annual report", "findings", "methodology", "conclusion", "audit report"),
}

CLASSIFICATION_PROMPT = """Classify the document into EXACTLY one category:
Invoices | Resumes | Contracts | Legal notices | Reports | Other documents
Return JSON only: {"category": "<label>", "confidence": 0.0-1.0, "reasoning": "<1 short sentence>"}"""


@dataclass
class ClassificationResult:
    document_id: str
    category: str
    confidence: float
    method: str  # "openai" | "rule_fallback" | "skipped" | "failed"
    reasoning: str | None = None
    needs_review: bool = False
    model_used: str | None = None
    total_tokens: int = 0
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DocumentClassifier(OpenAIClientBase):
    """Classifies documents via OpenAI (inherits retry/JSON logic) or offline keyword rules."""

    def __init__(self, confidence_threshold: float = 0.70, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.confidence_threshold = confidence_threshold

    @staticmethod
    def normalize_category(raw: str | None) -> str:
        if not raw:
            return DocumentCategory.OTHER.value
        clean = raw.strip()
        if clean in ALLOWED_CATEGORIES:
            return clean
        key = clean.lower().rstrip("s") if clean.lower() not in _CATEGORY_ALIASES else clean.lower()
        return _CATEGORY_ALIASES.get(clean.lower(), _CATEGORY_ALIASES.get(key, DocumentCategory.OTHER)).value

    @staticmethod
    def _build_digest(doc: ExtractedDocument, ai_res: AIExtractionResult | None = None) -> str:
        parts = [f"Filename: {doc.original_filename}"]
        if ai_res and ai_res.status == "success":
            if ai_res.fields.document_type:
                parts.append(f"Type: {ai_res.fields.document_type}")
            if ai_res.fields.summary:
                parts.append(f"Summary: {ai_res.fields.summary}")
        parts.append(f"Excerpt:\n{doc.full_text.strip()[:2500]}")
        return "\n".join(parts)

    def classify_with_rules(
        self, doc: ExtractedDocument, *, ai_extraction: AIExtractionResult | None = None,
        confidence_threshold: float | None = None,
    ) -> ClassificationResult:
        threshold = confidence_threshold if confidence_threshold is not None else self.confidence_threshold
        hay = f"{doc.original_filename} {doc.full_text[:4000]}".lower()
        if ai_extraction and ai_extraction.fields.invoice_number:
            hay += " invoice"
        best_cat, hits = max(
            ((cat, sum(1 for kw in kws if kw in hay)) for cat, kws in _RULE_KEYWORDS.items()),
            key=lambda x: x[1],
        )
        if hits == 0:
            return ClassificationResult(doc.document_id, DocumentCategory.OTHER.value, 0.35, "rule_fallback", "No strong keyword match.", True)
        conf = round(min(0.45 + hits * 0.12, 0.88), 2)
        return ClassificationResult(doc.document_id, best_cat.value, conf, "rule_fallback", f"Matched {hits} keyword(s).", conf < threshold)

    def classify(
        self, doc: ExtractedDocument, *, ai_extraction: AIExtractionResult | None = None,
        client: Any | None = None, model: str | None = None, confidence_threshold: float | None = None,
        fallback_to_rules: bool = False, max_retries: int | None = None, sleep_fn: Callable[[float], None] = time.sleep,
    ) -> ClassificationResult:
        if doc.extraction_status != "success" or not doc.full_text.strip():
            return ClassificationResult(doc.document_id, DocumentCategory.OTHER.value, 0.0, "skipped", "No text available.", True, error_code="NO_TEXT_AVAILABLE")

        threshold = confidence_threshold if confidence_threshold is not None else self.confidence_threshold
        try:
            payload, tokens, _attempts, used_model = self.call_json(
                CLASSIFICATION_PROMPT, self._build_digest(doc, ai_extraction),
                client=client, model=model, max_retries=max_retries, sleep_fn=sleep_fn,
            )
            category = self.normalize_category(payload.get("category"))
            try:
                conf = round(max(0.0, min(float(payload.get("confidence", 0.0)), 1.0)), 2)
            except (TypeError, ValueError):
                conf = 0.0
            reason = str(payload.get("reasoning", "")).strip()[:200] or None
            logger.info("Classified document_id=%s category='%s' confidence=%.2f", doc.document_id, category, conf)
            return ClassificationResult(doc.document_id, category, conf, "openai", reason, conf < threshold, used_model, tokens["total"])
        except OpenAIProcessingError as exc:
            logger.warning("Classification failed document_id=%s code=%s fallback=%s", doc.document_id, exc.code, fallback_to_rules)
            if fallback_to_rules:
                res = self.classify_with_rules(doc, ai_extraction=ai_extraction, confidence_threshold=threshold)
                res.error_code, res.error_message = exc.code, exc.message
                return res
            return ClassificationResult(doc.document_id, DocumentCategory.OTHER.value, 0.0, "failed", needs_review=True, model_used=model or self.model, error_code=exc.code, error_message=exc.message)

    def classify_batch(
        self, docs: Iterable[ExtractedDocument], *, ai_extractions: dict[str, AIExtractionResult] | None = None,
        client: Any | None = None, fallback_to_rules: bool = False, **kwargs: Any,
    ) -> list[ClassificationResult]:
        doc_list, ext_map = list(docs), ai_extractions or {}
        if not doc_list:
            return []
        try:
            shared = self.get_client(client)
        except OpenAIProcessingError as exc:
            if fallback_to_rules:
                return [self.classify_with_rules(d, ai_extraction=ext_map.get(d.document_id)) for d in doc_list]
            return [ClassificationResult(d.document_id, DocumentCategory.OTHER.value, 0.0, "failed", needs_review=True, error_code=exc.code, error_message=exc.message) for d in doc_list]
        return [self.classify(d, ai_extraction=ext_map.get(d.document_id), client=shared, fallback_to_rules=fallback_to_rules, **kwargs) for d in doc_list]


# Convenience aliases
_DEFAULT_CLASSIFIER = DocumentClassifier()
normalize_category = DocumentClassifier.normalize_category
classify_with_rules = _DEFAULT_CLASSIFIER.classify_with_rules
classify_document = _DEFAULT_CLASSIFIER.classify
classify_documents_batch = _DEFAULT_CLASSIFIER.classify_batch
