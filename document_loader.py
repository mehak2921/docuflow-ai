"""document_loader.py — Module 1: Upload validation, hashing & batch loading (OOP)."""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

from config import CONFIG, get_logger

logger = get_logger(__name__)


class DocumentFormat(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    IMAGE = "image"


FORMAT_MAP: dict[str, tuple[DocumentFormat, str]] = {
    ".pdf": (DocumentFormat.PDF, "application/pdf"),
    ".docx": (
        DocumentFormat.DOCX,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    ".txt": (DocumentFormat.TXT, "text/plain"),
    ".jpg": (DocumentFormat.IMAGE, "image/jpeg"),
    ".jpeg": (DocumentFormat.IMAGE, "image/jpeg"),
    ".png": (DocumentFormat.IMAGE, "image/png"),
}
SUPPORTED_EXTENSIONS: tuple[str, ...] = tuple(FORMAT_MAP.keys())
PNG_SIGNATURE, JPEG_SIGNATURE, PDF_SIGNATURE = b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"%PDF-"
ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class DocumentValidationError(Exception):
    """Raised when a file fails format, size, or integrity checks."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class LoadedDocument:
    document_id: str
    original_filename: str
    safe_filename: str
    extension: str
    doc_format: DocumentFormat
    mime_type: str
    size_bytes: int
    sha256_hash: str
    uploaded_at: str
    content_bytes: bytes = field(repr=False)
    source_path: str | None = None
    stored_path: str | None = None
    is_duplicate: bool = False
    duplicate_of_id: str | None = None

    def to_metadata_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("content_bytes", None)
        data["doc_format"] = self.doc_format.value
        return data


@dataclass
class RejectedDocument:
    original_filename: str
    extension: str
    size_bytes: int | None
    error_code: str
    error_message: str
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BatchLoadResult:
    loaded: list[LoadedDocument] = field(default_factory=list)
    rejected: list[RejectedDocument] = field(default_factory=list)

    @property
    def total_submitted(self) -> int:
        return len(self.loaded) + len(self.rejected)

    @property
    def accepted_count(self) -> int:
        return len(self.loaded)

    @property
    def rejected_count(self) -> int:
        return len(self.rejected)

    @property
    def duplicate_count(self) -> int:
        return sum(1 for d in self.loaded if d.is_duplicate)

    def summary(self) -> dict[str, int]:
        return {
            "total_submitted": self.total_submitted,
            "accepted": self.accepted_count,
            "rejected": self.rejected_count,
            "duplicates_in_batch": self.duplicate_count,
        }


class DocumentLoader:
    """Validates, hashes, sanitizes, and batch-loads multi-format documents."""

    def __init__(self, max_size_bytes: int | None = None, max_batch_files: int | None = None) -> None:
        self.max_size_bytes = max_size_bytes if max_size_bytes is not None else CONFIG.max_file_size_bytes
        self.max_batch_files = max_batch_files if max_batch_files is not None else CONFIG.max_batch_files

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def generate_id() -> str:
        return f"DOC-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"

    @staticmethod
    def sanitize_filename(filename: str) -> str:
        base = Path(filename.replace("\\", "/")).name
        return _SAFE_NAME_RE.sub("_", base).strip("._") or "unnamed_document"

    @staticmethod
    def compute_sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def detect_format(filename: str) -> tuple[str, DocumentFormat, str]:
        ext = Path(filename).suffix.lower()
        if ext not in FORMAT_MAP:
            allowed = ", ".join(SUPPORTED_EXTENSIONS)
            raise DocumentValidationError(
                "UNSUPPORTED_FORMAT",
                f"Unsupported file format '{ext or 'none'}'. Allowed: {allowed}.",
            )
        doc_format, mime = FORMAT_MAP[ext]
        return ext, doc_format, mime

    def validate_size(self, size_bytes: int, limit: int | None = None) -> None:
        max_bytes = limit if limit is not None else self.max_size_bytes
        if size_bytes <= 0:
            raise DocumentValidationError("EMPTY_FILE", "The uploaded file is empty (0 bytes).")
        if size_bytes > max_bytes:
            raise DocumentValidationError(
                "FILE_TOO_LARGE",
                f"File size ({size_bytes / 1048576:.2f} MB) exceeds {max_bytes / 1048576:.2f} MB limit.",
            )

    @staticmethod
    def validate_integrity(data: bytes, ext: str) -> None:
        if ext == ".pdf" and PDF_SIGNATURE not in data[:1024]:
            raise DocumentValidationError("INVALID_PDF", "File missing valid PDF header (%PDF-).")
        if ext == ".png" and not data.startswith(PNG_SIGNATURE):
            raise DocumentValidationError("INVALID_PNG", "File missing valid PNG signature.")
        if ext in (".jpg", ".jpeg") and not data.startswith(JPEG_SIGNATURE):
            raise DocumentValidationError("INVALID_JPEG", "File missing valid JPEG signature.")
        if ext == ".docx":
            if not data.startswith(ZIP_SIGNATURES):
                raise DocumentValidationError("INVALID_DOCX", "DOCX is not a valid ZIP archive.")
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    if "word/document.xml" not in zf.namelist():
                        raise DocumentValidationError("INVALID_DOCX", "DOCX missing word/document.xml.")
                    if (bad := zf.testzip()) is not None:
                        raise DocumentValidationError("CORRUPTED_DOCX", f"DOCX CRC failed on '{bad}'.")
            except zipfile.BadZipFile as exc:
                raise DocumentValidationError("CORRUPTED_DOCX", "Corrupted DOCX archive.") from exc
        if ext == ".txt":
            if b"\x00" in data[:8192]:
                raise DocumentValidationError("BINARY_TXT", "TXT contains null bytes (binary file).")
            for enc in ("utf-8-sig", "utf-8", "latin-1"):
                try:
                    data.decode(enc)
                    return
                except UnicodeDecodeError:
                    continue
            raise DocumentValidationError("UNREADABLE_TXT", "TXT encoding could not be decoded.")

    @staticmethod
    def _read_source(source: Any) -> tuple[str, bytes, str | None]:
        if isinstance(source, (str, Path)):
            path = Path(source)
            if not path.is_file():
                raise DocumentValidationError("FILE_NOT_FOUND", f"File not found: '{path.name}'.")
            try:
                return path.name, path.read_bytes(), str(path.resolve())
            except OSError as exc:
                raise DocumentValidationError("READ_ERROR", f"Cannot read '{path.name}'.") from exc

        name = getattr(source, "name", None)
        if not name:
            raise DocumentValidationError("MISSING_FILENAME", "Uploaded object lacks a filename.")
        try:
            if hasattr(source, "getvalue"):
                data = source.getvalue()
            elif hasattr(source, "read"):
                if hasattr(source, "seek"):
                    source.seek(0)
                data = source.read()
            else:
                raise DocumentValidationError("INVALID_SOURCE", "Expected path or file stream.")
        except DocumentValidationError:
            raise
        except Exception as exc:
            raise DocumentValidationError("READ_ERROR", f"Failed to read stream for '{name}'.") from exc

        if not isinstance(data, (bytes, bytearray)):
            raise DocumentValidationError("INVALID_CONTENT", "File content must be bytes.")
        return str(name), bytes(data), None

    @staticmethod
    def save(doc: LoadedDocument, target_dir: str | Path | None = None) -> Path:
        folder = Path(target_dir) if target_dir is not None else CONFIG.upload_dir
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"{doc.document_id}{doc.extension}"
        dest.write_bytes(doc.content_bytes)
        doc.stored_path = str(dest.resolve())
        logger.info("Stored document_id=%s format=%s size_bytes=%d", doc.document_id, doc.doc_format.value, doc.size_bytes)
        return dest

    def load(
        self,
        source: Any,
        *,
        max_size_bytes: int | None = None,
        persist_to_disk: bool = False,
        target_dir: str | Path | None = None,
    ) -> LoadedDocument:
        raw_name, data, src_path = self._read_source(source)
        ext, fmt, mime = self.detect_format(raw_name)
        self.validate_size(len(data), max_size_bytes)
        self.validate_integrity(data, ext)

        doc = LoadedDocument(
            document_id=self.generate_id(),
            original_filename=Path(raw_name.replace("\\", "/")).name,
            safe_filename=self.sanitize_filename(raw_name),
            extension=ext,
            doc_format=fmt,
            mime_type=mime,
            size_bytes=len(data),
            sha256_hash=self.compute_sha256(data),
            uploaded_at=self._now_iso(),
            content_bytes=data,
            source_path=src_path,
        )
        if persist_to_disk:
            self.save(doc, target_dir)
        logger.info(
            "Loaded document_id=%s ext=%s size_bytes=%d sha256=%s",
            doc.document_id, ext, doc.size_bytes, doc.sha256_hash[:12],
        )
        return doc

    def load_batch(
        self,
        sources: Iterable[Any],
        *,
        max_size_bytes: int | None = None,
        max_batch_files: int | None = None,
        persist_to_disk: bool = False,
        target_dir: str | Path | None = None,
        existing_hashes: dict[str, str] | None = None,
    ) -> BatchLoadResult:
        limit = max_batch_files if max_batch_files is not None else self.max_batch_files
        seen = dict(existing_hashes or {})
        result = BatchLoadResult()
        items = list(sources)
        if len(items) > limit:
            logger.warning("Batch size %d exceeds limit %d; extras rejected.", len(items), limit)

        for idx, source in enumerate(items):
            name = Path(source).name if isinstance(source, (str, Path)) else str(getattr(source, "name", f"item_{idx}"))
            ext = Path(name).suffix.lower()
            if idx >= limit:
                result.rejected.append(
                    RejectedDocument(name, ext, None, "BATCH_LIMIT_EXCEEDED", f"Batch limit of {limit} exceeded.", self._now_iso())
                )
                continue
            try:
                doc = self.load(source, max_size_bytes=max_size_bytes, persist_to_disk=persist_to_disk, target_dir=target_dir)
            except DocumentValidationError as exc:
                logger.warning("Rejected index=%d ext=%s code=%s", idx, ext or "none", exc.code)
                result.rejected.append(RejectedDocument(name, ext, None, exc.code, exc.message, self._now_iso()))
                continue

            if doc.sha256_hash in seen:
                doc.is_duplicate, doc.duplicate_of_id = True, seen[doc.sha256_hash]
                logger.info("Duplicate document_id=%s duplicate_of=%s", doc.document_id, doc.duplicate_of_id)
            else:
                seen[doc.sha256_hash] = doc.document_id
            result.loaded.append(doc)

        logger.info("Batch load complete: %s", result.summary())
        return result

    def load_directory(self, directory: str | Path, *, recursive: bool = False, **kwargs: Any) -> BatchLoadResult:
        folder = Path(directory)
        if not folder.is_dir():
            raise FileNotFoundError(f"Directory does not exist: {folder}")
        it = folder.rglob("*") if recursive else folder.iterdir()
        return self.load_batch(sorted(p for p in it if p.is_file() and p.name != ".gitkeep"), **kwargs)


# Convenience module-level aliases backed by a shared DocumentLoader instance
_DEFAULT_LOADER = DocumentLoader()
generate_document_id = _DEFAULT_LOADER.generate_id
sanitize_filename = _DEFAULT_LOADER.sanitize_filename
compute_sha256 = _DEFAULT_LOADER.compute_sha256
detect_format = _DEFAULT_LOADER.detect_format
validate_file_size = _DEFAULT_LOADER.validate_size
validate_file_integrity = _DEFAULT_LOADER.validate_integrity
save_document_bytes = _DEFAULT_LOADER.save
load_document = _DEFAULT_LOADER.load
load_documents_batch = _DEFAULT_LOADER.load_batch
load_directory = _DEFAULT_LOADER.load_directory
