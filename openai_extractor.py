"""openai_extractor.py — Module 3: OpenAI structured JSON extraction (OOP + Base Class)."""

from __future__ import annotations

import json
import random
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable

from config import CONFIG, get_logger
from pdf_extractor import ExtractedDocument

logger = get_logger(__name__)

try:
    from openai import (
        APIConnectionError, APIStatusError, APITimeoutError,
        AuthenticationError, BadRequestError, OpenAI, RateLimitError,
    )
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore[assignment,misc]
    APIConnectionError = APIStatusError = APITimeoutError = Exception  # type: ignore[assignment,misc]
    AuthenticationError = BadRequestError = RateLimitError = Exception  # type: ignore[assignment,misc]


EXTRACTION_SYSTEM_PROMPT = """Extract factual information ONLY from the document text and return valid JSON:
{
  "document_type": string | null,
  "names": [string],
  "emails": [string],
  "phone_numbers": [string],
  "important_dates": [string],
  "reference_numbers": [string],
  "invoice_number": string | null,
  "key_information": {string: string | number | null},
  "summary": string | null
}
Rules: NEVER invent data. Return null for missing scalars and [] for empty lists."""


class OpenAIProcessingError(Exception):
    def __init__(self, code: str, message: str, *, attempts: int = 1) -> None:
        super().__init__(message)
        self.code, self.message, self.attempts = code, message, attempts


@dataclass
class ExtractedFields:
    document_type: str | None = None
    names: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    phone_numbers: list[str] = field(default_factory=list)
    important_dates: list[str] = field(default_factory=list)
    reference_numbers: list[str] = field(default_factory=list)
    invoice_number: str | None = None
    key_information: dict[str, Any] = field(default_factory=dict)
    summary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AIExtractionResult:
    document_id: str
    status: str  # "success" | "skipped" | "failed" | "offline_fallback"
    fields: ExtractedFields = field(default_factory=ExtractedFields)
    model_used: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    truncated: bool = False
    attempts: int = 0
    grounding_warnings: list[str] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class OpenAIClientBase:
    """Shared base class for OpenAI-powered modules (client, retries, JSON parsing)."""

    def __init__(self, model: str | None = None, max_retries: int | None = None, client: Any | None = None) -> None:
        self.model = model or CONFIG.openai_model
        self.max_retries = CONFIG.openai_max_retries if max_retries is None else max_retries
        self.client = client

    @staticmethod
    def build_client(api_key: str | None = None, base_url: str | None = None) -> Any:
        if OpenAI is None:
            raise OpenAIProcessingError("MISSING_OPENAI_SDK", "Install the `openai` package.")
        key = (api_key if api_key is not None else CONFIG.openai_api_key).strip()
        if not key or key.startswith("your_openai_api_key"):
            raise OpenAIProcessingError("MISSING_API_KEY", "OPENAI_API_KEY is missing in `.env`.")
        resolved_base = (base_url if base_url is not None else CONFIG.openai_base_url).strip() or None
        return OpenAI(api_key=key, base_url=resolved_base, timeout=CONFIG.openai_timeout_seconds, max_retries=0)

    def get_client(self, override: Any | None = None) -> Any:
        if override is not None:
            return override
        if self.client is None:
            self.client = self.build_client()
        return self.client

    @staticmethod
    def call_with_retries(
        operation: Callable[[], Any], *, max_retries: int | None = None,
        base_delay: float = 1.0, sleep_fn: Callable[[float], None] = time.sleep,
    ) -> tuple[Any, int]:
        max_attempts = max(1, (CONFIG.openai_max_retries if max_retries is None else max_retries) + 1)
        for attempt in range(1, max_attempts + 1):
            try:
                return operation(), attempt
            except AuthenticationError as exc:
                raise OpenAIProcessingError("AUTHENTICATION_ERROR", "Invalid OPENAI_API_KEY.", attempts=attempt) from exc
            except BadRequestError as exc:
                raise OpenAIProcessingError("BAD_REQUEST", f"OpenAI rejected request: {exc}", attempts=attempt) from exc
            except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
                code = "RATE_LIMITED" if isinstance(exc, RateLimitError) else "NETWORK_OR_TIMEOUT"
                if attempt >= max_attempts:
                    raise OpenAIProcessingError(code, f"Failed after {attempt} attempt(s).", attempts=attempt) from exc
                sleep_fn(min(base_delay * (2 ** (attempt - 1)), 20.0) + random.uniform(0, 0.5))
            except APIStatusError as exc:
                status = getattr(exc, "status_code", 0)
                if status not in (429, 500, 502, 503, 504) or attempt >= max_attempts:
                    raise OpenAIProcessingError(f"API_STATUS_{status}", f"OpenAI HTTP {status}.", attempts=attempt) from exc
                sleep_fn(min(base_delay * (2 ** (attempt - 1)), 20.0))
            except Exception as exc:
                raise OpenAIProcessingError("UNEXPECTED_API_ERROR", type(exc).__name__, attempts=attempt) from exc
        raise OpenAIProcessingError("RETRY_EXHAUSTED", "Retries exhausted.")

    @staticmethod
    def parse_json(content: str | None) -> dict[str, Any]:
        if not content or not content.strip():
            raise OpenAIProcessingError("EMPTY_MODEL_RESPONSE", "Empty OpenAI response.")
        cleaned = content.strip()
        if cleaned.startswith("```"):
            lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise OpenAIProcessingError("INVALID_JSON_RESPONSE", f"Malformed JSON: {exc.msg}") from exc
        if not isinstance(data, dict):
            raise OpenAIProcessingError("INVALID_JSON_SCHEMA", "Expected top-level JSON object.")
        return data

    def call_json(
        self, system_prompt: str, user_prompt: str, *, client: Any | None = None,
        model: str | None = None, max_retries: int | None = None, sleep_fn: Callable[[float], None] = time.sleep,
    ) -> tuple[dict[str, Any], dict[str, int], int, str]:
        api = self.get_client(client)
        target = model or self.model
        retries = self.max_retries if max_retries is None else max_retries

        def _invoke(use_json_mode: bool = True) -> Any:
            kwargs: dict[str, Any] = {
                "model": target,
                "temperature": 0.0,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if use_json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            return api.chat.completions.create(**kwargs)

        try:
            resp, attempts = self.call_with_retries(lambda: _invoke(True), max_retries=retries, sleep_fn=sleep_fn)
        except OpenAIProcessingError as exc:
            # Some OpenRouter free models reject `response_format=json_object`; retry without it
            if exc.code == "BAD_REQUEST":
                resp, attempts = self.call_with_retries(lambda: _invoke(False), max_retries=retries, sleep_fn=sleep_fn)
            else:
                raise
        payload = self.parse_json(resp.choices[0].message.content)
        usage = getattr(resp, "usage", None)
        p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
        c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
        tokens = {"prompt": p_tok, "completion": c_tok, "total": int(getattr(usage, "total_tokens", p_tok + c_tok) or 0)}
        return payload, tokens, attempts, target


class OpenAIExtractor(OpenAIClientBase):
    """Extracts structured JSON fields from text with token trimming & grounding checks."""

    @staticmethod
    def prepare_text(text: str, *, max_chars: int | None = None) -> tuple[str, bool]:
        limit = max_chars if max_chars is not None else CONFIG.openai_max_input_chars
        cleaned = (text or "").strip()
        if len(cleaned) <= limit:
            return cleaned, False
        marker = "\n\n[... middle content omitted to reduce token usage ...]\n\n"
        usable = max(limit - len(marker), 200)
        head = int(usable * 0.7)
        return f"{cleaned[:head].rstrip()}{marker}{cleaned[-(usable - head):].lstrip()}", True

    @staticmethod
    def _str(val: Any) -> str | None:
        if val is None:
            return None
        txt = str(val).strip()
        return None if not txt or txt.lower() in ("null", "none", "n/a") else txt

    @classmethod
    def _str_list(cls, val: Any) -> list[str]:
        items = [val] if isinstance(val, str) else (val if isinstance(val, list) else [])
        seen: set[str] = set()
        out: list[str] = []
        for item in items:
            if (txt := cls._str(item)) and txt.casefold() not in seen:
                seen.add(txt.casefold())
                out.append(txt)
        return out

    @classmethod
    def normalize_payload(cls, payload: dict[str, Any]) -> ExtractedFields:
        raw_info = payload.get("key_information")
        info = {
            k: (v if isinstance(v, (int, float, bool)) or v is None else cls._str(v))
            for k, v in (raw_info.items() if isinstance(raw_info, dict) else [])
            if cls._str(k)
        }
        return ExtractedFields(
            document_type=cls._str(payload.get("document_type")),
            names=cls._str_list(payload.get("names")),
            emails=cls._str_list(payload.get("emails")),
            phone_numbers=cls._str_list(payload.get("phone_numbers")),
            important_dates=cls._str_list(payload.get("important_dates")),
            reference_numbers=cls._str_list(payload.get("reference_numbers")),
            invoice_number=cls._str(payload.get("invoice_number")),
            key_information=info,
            summary=cls._str(payload.get("summary")),
        )

    @staticmethod
    def check_grounding(fields: ExtractedFields, source_text: str) -> list[str]:
        hay = source_text.casefold()
        warnings: list[str] = []
        if any(e.casefold() not in hay for e in fields.emails):
            warnings.append("ungrounded_email")
        if fields.invoice_number and fields.invoice_number.casefold() not in hay:
            warnings.append("ungrounded_invoice_number")
        if any(r.casefold() not in hay for r in fields.reference_numbers):
            warnings.append("ungrounded_reference_number")
        return warnings

    def extract(
        self, doc: ExtractedDocument, *, client: Any | None = None, model: str | None = None,
        max_chars: int | None = None, max_retries: int | None = None, sleep_fn: Callable[[float], None] = time.sleep,
    ) -> AIExtractionResult:
        if doc.extraction_status != "success" or not doc.full_text.strip():
            logger.info("Skipping OpenAI extraction document_id=%s status=%s", doc.document_id, doc.extraction_status)
            return AIExtractionResult(doc.document_id, "skipped", error_code="NO_TEXT_AVAILABLE", error_message="No text extracted.")

        compact, truncated = self.prepare_text(doc.full_text, max_chars=max_chars)
        try:
            payload, tokens, attempts, used_model = self.call_json(
                EXTRACTION_SYSTEM_PROMPT, f"Document text:\n\n{compact}",
                client=client, model=model, max_retries=max_retries, sleep_fn=sleep_fn,
            )
            fields = self.normalize_payload(payload)
            warnings = self.check_grounding(fields, doc.full_text)
            logger.info(
                "OpenAI extraction success document_id=%s model=%s attempts=%d tokens=%d truncated=%s",
                doc.document_id, used_model, attempts, tokens["total"], truncated,
            )
            return AIExtractionResult(
                doc.document_id, "success", fields, used_model,
                tokens["prompt"], tokens["completion"], tokens["total"], truncated, attempts, warnings,
            )
        except OpenAIProcessingError as exc:
            logger.warning("OpenAI extraction failed document_id=%s code=%s attempts=%d", doc.document_id, exc.code, exc.attempts)
            return AIExtractionResult(
                doc.document_id, "failed", model_used=model or self.model,
                truncated=truncated, attempts=exc.attempts, error_code=exc.code, error_message=exc.message,
            )

    def extract_batch(self, docs: Iterable[ExtractedDocument], *, client: Any | None = None, **kwargs: Any) -> list[AIExtractionResult]:
        doc_list = list(docs)
        if not doc_list:
            return []
        try:
            shared = self.get_client(client)
        except OpenAIProcessingError as exc:
            return [AIExtractionResult(d.document_id, "failed", error_code=exc.code, error_message=exc.message) for d in doc_list]
        results = [self.extract(d, client=shared, **kwargs) for d in doc_list]
        logger.info("Batch OpenAI extraction total=%d tokens=%d", len(results), sum(r.total_tokens for r in results))
        return results


# Convenience aliases
_DEFAULT_EXTRACTOR = OpenAIExtractor()
build_openai_client = OpenAIClientBase.build_client
call_with_retries = OpenAIClientBase.call_with_retries
parse_json_response = OpenAIClientBase.parse_json
prepare_text_for_llm = OpenAIExtractor.prepare_text
normalize_extracted_payload = OpenAIExtractor.normalize_payload
check_grounding = OpenAIExtractor.check_grounding
extract_information = _DEFAULT_EXTRACTOR.extract
extract_information_batch = _DEFAULT_EXTRACTOR.extract_batch
