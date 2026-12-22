"""
tests/test_openai_modules.py
----------------------------
Offline unit tests for Modules 3 & 4 (`openai_extractor.py` &
`document_classifier.py`) using mocked OpenAI clients so zero API credits
are spent during testing.
"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from openai import APITimeoutError, RateLimitError

from document_classifier import (
    DocumentCategory,
    classify_document,
    classify_with_rules,
    normalize_category,
)
from openai_extractor import (
    ExtractedFields,
    check_grounding,
    extract_information,
    extract_information_batch,
    parse_json_response,
    prepare_text_for_llm,
)
from pdf_extractor import ExtractedDocument


def _sample_doc(
    text: str,
    *,
    doc_id: str = "DOC-20261222-TEST0001",
    filename: str = "invoice_1001.pdf",
    status: str = "success",
) -> ExtractedDocument:
    return ExtractedDocument(
        document_id=doc_id,
        original_filename=filename,
        doc_format="pdf",
        sha256_hash="a" * 64,
        full_text=text,
        extraction_method="direct_pdf",
        extraction_status=status,
        page_count=1,
        char_count=len(text),
        word_count=len(text.split()),
    )


def _mock_response(
    payload: dict | str,
    *,
    prompt_tokens: int = 120,
    completion_tokens: int = 60,
) -> SimpleNamespace:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


class FakeOpenAIClient:
    """Minimal stand-in mimicking `client.chat.completions.create(...)`."""

    def __init__(self, outcomes: list[object]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _make_rate_limit_error() -> RateLimitError:
    return RateLimitError(
        message="Rate limit exceeded",
        response=SimpleNamespace(request=SimpleNamespace(), status_code=429, headers={}),
        body={"error": {"message": "Rate limit exceeded"}},
    )


class TestOpenAIExtractor(unittest.TestCase):
    def test_prepare_text_truncates_preserving_head_and_tail(self) -> None:
        long_text = "HEADER_START " + ("x" * 2000) + " FOOTER_TOTAL_999"
        compact, truncated = prepare_text_for_llm(long_text, max_chars=500)
        self.assertTrue(truncated)
        self.assertLessEqual(len(compact), 500)
        self.assertIn("HEADER_START", compact)
        self.assertIn("FOOTER_TOTAL_999", compact)
        self.assertIn("middle content omitted", compact)

    def test_parse_json_strips_markdown_code_fences(self) -> None:
        fenced = '```json\n{"document_type": "Invoice", "invoice_number": "INV-1"}\n```'
        parsed = parse_json_response(fenced)
        self.assertEqual(parsed["invoice_number"], "INV-1")

    def test_extract_information_success_and_dedupes(self) -> None:
        doc = _sample_doc(
            "Invoice INV-2026-42 from Acme Corp to Iota Analytics. "
            "Contact: billing@acme.example Phone: +91-9876543210 Date: 2026-12-20 REF-88"
        )
        fake_client = FakeOpenAIClient(
            [
                _mock_response(
                    {
                        "document_type": "Invoice",
                        "names": ["Acme Corp", "acme corp", "Iota Analytics"],
                        "emails": ["billing@acme.example"],
                        "phone_numbers": ["+91-9876543210"],
                        "important_dates": ["2026-12-20"],
                        "reference_numbers": ["REF-88"],
                        "invoice_number": "INV-2026-42",
                        "key_information": {"currency": "USD"},
                        "summary": "Invoice from Acme Corp to Iota Analytics.",
                    }
                )
            ]
        )

        result = extract_information(doc, client=fake_client)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.fields.invoice_number, "INV-2026-42")
        self.assertEqual(result.fields.names, ["Acme Corp", "Iota Analytics"])
        self.assertEqual(result.total_tokens, 180)
        self.assertEqual(result.grounding_warnings, [])

    def test_extract_information_retries_on_rate_limit(self) -> None:
        doc = _sample_doc("Invoice INV-777 from Beta LLC")
        fake_client = FakeOpenAIClient(
            [
                _make_rate_limit_error(),
                _mock_response(
                    {
                        "document_type": "Invoice",
                        "names": ["Beta LLC"],
                        "emails": [],
                        "phone_numbers": [],
                        "important_dates": [],
                        "reference_numbers": [],
                        "invoice_number": "INV-777",
                        "key_information": {},
                        "summary": None,
                    }
                ),
            ]
        )

        result = extract_information(
            doc,
            client=fake_client,
            max_retries=2,
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(result.status, "success")
        self.assertEqual(result.attempts, 2)

    def test_extract_information_handles_timeout_gracefully(self) -> None:
        doc = _sample_doc("Some document text")
        fake_client = FakeOpenAIClient(
            [APITimeoutError(request=SimpleNamespace())] * 2
        )

        result = extract_information(
            doc,
            client=fake_client,
            max_retries=1,
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, "NETWORK_OR_TIMEOUT")
        self.assertEqual(result.attempts, 2)

    def test_skips_empty_or_failed_documents(self) -> None:
        empty_doc = _sample_doc("", status="empty")
        fake_client = FakeOpenAIClient([])
        result = extract_information(empty_doc, client=fake_client)
        self.assertEqual(result.status, "skipped")
        self.assertEqual(len(fake_client.calls), 0)

    def test_grounding_flags_hallucinated_identifiers(self) -> None:
        fields = ExtractedFields(
            emails=["invented@nowhere.com"],
            invoice_number="INV-FAKE-999",
            reference_numbers=["REF-FAKE"],
        )
        warnings = check_grounding(fields, "Plain note with no emails or numbers.")
        self.assertIn("ungrounded_email", warnings)
        self.assertIn("ungrounded_invoice_number", warnings)
        self.assertIn("ungrounded_reference_number", warnings)

    def test_batch_extraction_reuses_client(self) -> None:
        docs = [
            _sample_doc("Invoice INV-1", doc_id="D1"),
            _sample_doc("", doc_id="D2", status="empty"),
        ]
        fake_client = FakeOpenAIClient(
            [_mock_response({"document_type": "Invoice", "invoice_number": "INV-1"})]
        )
        results = extract_information_batch(docs, client=fake_client)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].status, "success")
        self.assertEqual(results[1].status, "skipped")
        self.assertEqual(len(fake_client.calls), 1)


class TestDocumentClassifier(unittest.TestCase):
    def test_normalize_category_variants(self) -> None:
        self.assertEqual(normalize_category("Invoice"), DocumentCategory.INVOICES.value)
        self.assertEqual(normalize_category("CV"), DocumentCategory.RESUMES.value)
        self.assertEqual(normalize_category("nda"), DocumentCategory.CONTRACTS.value)
        self.assertEqual(
            normalize_category("legal notice"),
            DocumentCategory.LEGAL_NOTICES.value,
        )
        self.assertEqual(normalize_category("Audit"), DocumentCategory.REPORTS.value)
        self.assertEqual(normalize_category("mystery"), DocumentCategory.OTHER.value)

    def test_classify_document_openai_and_review_flag(self) -> None:
        doc = _sample_doc("Quarterly Report Q4 2026: Executive summary and findings.")
        fake_client = FakeOpenAIClient(
            [
                _mock_response(
                    {
                        "category": "Reports",
                        "confidence": 0.94,
                        "reasoning": "Contains executive summary and quarterly findings.",
                    }
                )
            ]
        )
        result = classify_document(doc, client=fake_client)
        self.assertEqual(result.category, "Reports")
        self.assertEqual(result.method, "openai")
        self.assertFalse(result.needs_review)

        low_conf_client = FakeOpenAIClient(
            [
                _mock_response(
                    {"category": "Other documents", "confidence": 0.45, "reasoning": "Unclear."}
                )
            ]
        )
        low_res = classify_document(doc, client=low_conf_client)
        self.assertTrue(low_res.needs_review)

    def test_classify_falls_back_to_rules_when_enabled(self) -> None:
        doc = _sample_doc(
            "Tax Invoice INV-501. Bill To: Iota Analytics. Subtotal USD 500. Amount Due."
        )
        failing_client = FakeOpenAIClient([_make_rate_limit_error()])
        result = classify_document(
            doc,
            client=failing_client,
            max_retries=0,
            fallback_to_rules=True,
        )
        self.assertEqual(result.category, "Invoices")
        self.assertEqual(result.method, "rule_fallback")
        self.assertEqual(result.error_code, "RATE_LIMITED")

    def test_rule_classifier_detects_all_core_categories(self) -> None:
        samples = [
            ("Invoice INV-12 Amount Due Subtotal", "Invoices"),
            ("Resume: Work Experience, Education, Technical Skills", "Resumes"),
            ("Service Agreement: Effective Date and Terms and Conditions", "Contracts"),
            ("Legal Notice: Cease and Desist pursuant to court order", "Legal notices"),
            ("Executive Summary: Annual Report findings and conclusion", "Reports"),
            ("Grocery shopping reminder for Friday", "Other documents"),
        ]
        for text, expected in samples:
            with self.subTest(expected=expected):
                res = classify_with_rules(_sample_doc(text, filename="doc.txt"))
                self.assertEqual(res.category, expected)


if __name__ == "__main__":
    unittest.main()
