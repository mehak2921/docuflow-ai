"""config.py — Environment configuration and privacy-safe logging."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
if load_dotenv and (BASE_DIR / ".env").exists():
    load_dotenv(BASE_DIR / ".env")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class AppConfig:
    """Immutable settings loaded from environment variables / `.env`."""

    base_dir: Path = BASE_DIR
    upload_dir: Path = BASE_DIR / "uploads"
    output_dir: Path = BASE_DIR / "outputs"
    sample_dir: Path = BASE_DIR / "samples"
    log_dir: Path = BASE_DIR / "logs"

    max_file_size_mb: int = _env_int("MAX_FILE_SIZE_MB", 10)
    max_batch_files: int = _env_int("MAX_BATCH_FILES", 50)

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://openrouter.ai/api/v1")
    openai_model: str = os.getenv("OPENAI_MODEL", "nvidia/nemotron-3.5-super-vl:free")
    openai_max_retries: int = _env_int("OPENAI_MAX_RETRIES", 3)
    openai_timeout_seconds: int = _env_int("OPENAI_TIMEOUT_SECONDS", 30)
    openai_max_input_chars: int = _env_int("OPENAI_MAX_INPUT_CHARS", 12000)

    tesseract_cmd: str = os.getenv(
        "TESSERACT_CMD", r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    )
    ocr_language: str = os.getenv("OCR_LANGUAGE", "eng")
    ocr_min_text_chars: int = _env_int("OCR_MIN_TEXT_CHARS", 50)
    ocr_dpi: int = _env_int("OCR_DPI", 300)

    mysql_host: str = os.getenv("MYSQL_HOST", "localhost")
    mysql_port: int = _env_int("MYSQL_PORT", 3306)
    mysql_database: str = os.getenv("MYSQL_DATABASE", "doc_processor")
    mysql_user: str = os.getenv("MYSQL_USER", "root")
    mysql_password: str = os.getenv("MYSQL_PASSWORD", "")
    mysql_ssl: bool = os.getenv("MYSQL_SSL", "").strip().lower() in ("1", "true", "yes", "on") or _env_int("MYSQL_PORT", 3306) == 4000
    mysql_ssl_ca: str = os.getenv("MYSQL_SSL_CA", "")

    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    def ensure_directories(self) -> None:
        for path in (self.upload_dir, self.output_dir, self.sample_dir, self.log_dir):
            path.mkdir(parents=True, exist_ok=True)


CONFIG = AppConfig()


def get_logger(name: str) -> logging.Logger:
    """Return a console + file logger (`logs/app.log`). Log metadata only — never PII."""
    CONFIG.ensure_directories()
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(getattr(logging, CONFIG.log_level, logging.INFO))
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        "%Y-%m-%d %H:%M:%S",
    )
    for handler in (
        logging.StreamHandler(),
        logging.FileHandler(CONFIG.log_dir / "app.log", encoding="utf-8"),
    ):
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    logger.propagate = False
    return logger
