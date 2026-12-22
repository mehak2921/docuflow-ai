"""ocr_processor.py — Module 2B: Tesseract OCR & optional OCRmyPDF wrapper (OOP)."""

from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from config import CONFIG, get_logger

logger = get_logger(__name__)

try:
    from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError
except ImportError:  # pragma: no cover
    Image = ImageFilter = ImageOps = None  # type: ignore[assignment]
    UnidentifiedImageError = Exception  # type: ignore[assignment,misc]

try:
    import pytesseract
    from pytesseract import Output, TesseractError, TesseractNotFoundError
except ImportError:  # pragma: no cover
    pytesseract = Output = None  # type: ignore[assignment]
    TesseractError = TesseractNotFoundError = Exception  # type: ignore[assignment,misc]

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None  # type: ignore[assignment]


class OCRError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class OCRPageResult:
    page_number: int
    text: str
    char_count: int
    word_count: int
    confidence: float | None
    engine: str = "tesseract"
    language: str = "eng"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SearchablePDFResult:
    created: bool
    output_path: str | None
    message: str
    pdf_bytes: bytes | None = None


class OCRProcessor:
    """Encapsulates image preprocessing, Tesseract OCR, and optional OCRmyPDF."""

    def __init__(self, language: str | None = None, dpi: int | None = None) -> None:
        self.language = language or CONFIG.ocr_language
        self.dpi = dpi or CONFIG.ocr_dpi

    @staticmethod
    def configure_tesseract() -> str | None:
        if pytesseract is None:
            return None
        configured = (CONFIG.tesseract_cmd or "").strip()
        path = configured if configured and Path(configured).is_file() else shutil.which("tesseract")
        if path:
            pytesseract.pytesseract.tesseract_cmd = path
        return path

    def is_available(self) -> bool:
        return self.configure_tesseract() is not None

    @staticmethod
    def has_ocrmypdf() -> bool:
        if shutil.which("ocrmypdf"):
            return True
        try:
            import ocrmypdf  # noqa: F401
            return True
        except ImportError:
            return False

    def capabilities(self) -> dict[str, Any]:
        tpath = self.configure_tesseract()
        return {
            "tesseract_available": tpath is not None,
            "tesseract_path": tpath,
            "ocr_language": self.language,
            "ocr_dpi": self.dpi,
            "ocrmypdf_available": self.has_ocrmypdf(),
        }

    @staticmethod
    def preprocess(
        image: Any,
        *,
        grayscale: bool = True,
        autocontrast: bool = True,
        sharpen: bool = True,
        upscale_min_width: int = 1200,
    ) -> Any:
        if Image is None:
            raise OCRError("MISSING_PILLOW", "Pillow is required for image preprocessing.")
        img = ImageOps.exif_transpose(image)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        img = img.convert("L" if grayscale else "RGB")
        if upscale_min_width and 0 < img.size[0] < upscale_min_width:
            scale = min(upscale_min_width / img.size[0], 2.5)
            img = img.resize((int(img.size[0] * scale), int(img.size[1] * scale)), Image.Resampling.LANCZOS)
        if autocontrast:
            img = ImageOps.autocontrast(img, cutoff=1)
        if sharpen:
            img = img.filter(ImageFilter.SHARPEN)
        return img

    @staticmethod
    def _parse_ocr_data(data: dict[str, list[Any]]) -> tuple[str, float | None, int]:
        lines: dict[tuple[int, int, int], list[str]] = {}
        confs: list[float] = []
        words = 0
        for i, raw in enumerate(data.get("text", [])):
            token = str(raw or "").strip()
            if not token:
                continue
            key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
            lines.setdefault(key, []).append(token)
            words += 1
            try:
                conf = float(data["conf"][i])
                if conf >= 0:
                    confs.append(conf)
            except (TypeError, ValueError):
                pass
        text = "\n".join(" ".join(w) for _, w in sorted(lines.items())).strip()
        avg = round(sum(confs) / len(confs), 2) if confs else None
        return text, avg, words

    def extract_from_image(
        self,
        image: Any,
        *,
        page_number: int = 1,
        language: str | None = None,
        preprocess: bool = True,
        psm: int = 3,
        document_id: str | None = None,
    ) -> OCRPageResult:
        if pytesseract is None or not self.is_available():
            raise OCRError("TESSERACT_NOT_FOUND", "Tesseract OCR is not installed or TESSERACT_CMD is invalid.")
        lang = language or self.language
        prepared = self.preprocess(image) if preprocess else image
        try:
            data = pytesseract.image_to_data(prepared, lang=lang, config=f"--oem 3 --psm {psm}", output_type=Output.DICT)
        except TesseractError as exc:
            raise OCRError("TESSERACT_FAILED", f"Tesseract failed on page {page_number}: {exc}") from exc

        text, conf, words = self._parse_ocr_data(data)
        logger.info("OCR complete document_id=%s page=%d words=%d confidence=%s", document_id or "n/a", page_number, words, conf)
        return OCRPageResult(page_number, text, len(text), words, conf, "tesseract", lang)

    def extract_from_image_bytes(self, image_bytes: bytes, **kwargs: Any) -> OCRPageResult:
        if Image is None:
            raise OCRError("MISSING_PILLOW", "Pillow is not installed.")
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                img.load()
                return self.extract_from_image(img.copy(), **kwargs)
        except (UnidentifiedImageError, OSError) as exc:
            raise OCRError("CORRUPTED_IMAGE", f"Image could not be decoded: {exc}") from exc

    def extract_from_pdf_page(self, pdf_page: Any, *, page_number: int, dpi: int | None = None, **kwargs: Any) -> OCRPageResult:
        zoom = (dpi or self.dpi) / 72.0
        pixmap = pdf_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return self.extract_from_image_bytes(pixmap.tobytes("png"), page_number=page_number, **kwargs)

    def extract_from_pdf_bytes(self, pdf_bytes: bytes, *, page_numbers: list[int] | None = None, **kwargs: Any) -> list[OCRPageResult]:
        if fitz is None:
            raise OCRError("MISSING_PYMUPDF", "PyMuPDF is required to render PDF pages.")
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            pages = page_numbers if page_numbers is not None else list(range(1, len(doc) + 1))
            return [self.extract_from_pdf_page(doc[n - 1], page_number=n, **kwargs) for n in pages if 1 <= n <= len(doc)]

    def make_searchable_pdf(
        self, pdf_bytes: bytes, output_path: str | Path, *, language: str | None = None, document_id: str | None = None
    ) -> SearchablePDFResult:
        if not self.has_ocrmypdf():
            return SearchablePDFResult(False, None, "OCRmyPDF not installed; using direct Tesseract OCR instead.")
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.pdf"
            src.write_bytes(pdf_bytes)
            try:
                proc = subprocess.run(
                    ["ocrmypdf", "-l", language or self.language, "--skip-text", "--deskew", str(src), str(dest)],
                    capture_output=True, text=True, timeout=120, check=False,
                )
            except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
                return SearchablePDFResult(False, None, f"OCRmyPDF skipped: {type(exc).__name__}.")
            if proc.returncode != 0 or not dest.exists():
                logger.warning("OCRmyPDF failed document_id=%s code=%d", document_id or "n/a", proc.returncode)
                return SearchablePDFResult(False, None, f"OCRmyPDF exited with code {proc.returncode}.")
            return SearchablePDFResult(True, str(dest.resolve()), "Searchable PDF created.", dest.read_bytes())


# Convenience aliases
_DEFAULT_OCR = OCRProcessor()
configure_tesseract = _DEFAULT_OCR.configure_tesseract
is_tesseract_available = _DEFAULT_OCR.is_available
is_ocrmypdf_available = _DEFAULT_OCR.has_ocrmypdf
get_ocr_capabilities = _DEFAULT_OCR.capabilities
preprocess_image = _DEFAULT_OCR.preprocess
ocr_image = _DEFAULT_OCR.extract_from_image
ocr_image_bytes = _DEFAULT_OCR.extract_from_image_bytes
ocr_pdf_page = _DEFAULT_OCR.extract_from_pdf_page
ocr_pdf_bytes = _DEFAULT_OCR.extract_from_pdf_bytes
create_searchable_pdf = _DEFAULT_OCR.make_searchable_pdf
