"""database.py — Module 6A: Parameterized MySQL repository with offline fallback (OOP)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator

from config import CONFIG, get_logger
from data_validator import ProcessedDocumentRecord

logger = get_logger(__name__)

try:
    import mysql.connector
except ImportError:  # pragma: no cover
    mysql = None  # type: ignore[assignment]

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore[assignment]

SCHEMA_SQL: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS processing_batches (
        batch_id VARCHAR(64) PRIMARY KEY, total_documents INT NOT NULL,
        successful_extractions INT NOT NULL, failed_extractions INT NOT NULL,
        duplicate_count INT NOT NULL, needs_review_count INT NOT NULL,
        created_at VARCHAR(40) NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS documents (
        document_id VARCHAR(64) PRIMARY KEY, batch_id VARCHAR(64),
        filename VARCHAR(255) NOT NULL, doc_format VARCHAR(32) NOT NULL,
        sha256_hash CHAR(64) NOT NULL, extraction_method VARCHAR(32) NOT NULL,
        extraction_status VARCHAR(32) NOT NULL, page_count INT NOT NULL DEFAULT 0,
        ocr_used TINYINT(1) NOT NULL DEFAULT 0, ocr_confidence DECIMAL(5,2),
        category VARCHAR(64) NOT NULL, classification_confidence DECIMAL(4,2),
        validation_status VARCHAR(32) NOT NULL, duplicate_status VARCHAR(32) NOT NULL,
        duplicate_of_id VARCHAR(64), confidence_score DECIMAL(5,2),
        needs_manual_review TINYINT(1) NOT NULL DEFAULT 0, processed_at VARCHAR(40),
        INDEX idx_sha256 (sha256_hash),
        FOREIGN KEY (batch_id) REFERENCES processing_batches(batch_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS extracted_data (
        document_id VARCHAR(64) PRIMARY KEY, document_type VARCHAR(120),
        names_json JSON, emails_json JSON, phone_numbers_json JSON,
        important_dates_json JSON, reference_numbers_json JSON,
        invoice_number VARCHAR(120), key_information_json JSON, summary TEXT,
        ai_status VARCHAR(32), model_used VARCHAR(64), total_tokens INT DEFAULT 0,
        FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS validation_errors (
        id INT AUTO_INCREMENT PRIMARY KEY, document_id VARCHAR(64) NOT NULL,
        severity VARCHAR(16) NOT NULL, error_code VARCHAR(64) NOT NULL,
        field_name VARCHAR(64) NOT NULL, message TEXT NOT NULL, review_action TEXT,
        FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
)


@dataclass
class DatabaseStatus:
    available: bool
    driver_installed: bool
    message: str
    database: str
    host: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MySQLRepository:
    """Manages MySQL schema, duplicate hash lookups, and transactional batch saves."""

    def __init__(self) -> None:
        self.driver_installed = mysql is not None

    def _ssl_kwargs(self) -> dict[str, Any]:
        """Configure TLS/SSL automatically for TiDB Cloud Serverless & cloud MySQL."""
        if not CONFIG.mysql_ssl:
            return {}
        ca_path = (CONFIG.mysql_ssl_ca or "").strip()
        if not ca_path and certifi is not None:
            ca_path = certifi.where()
        if ca_path and Path(ca_path).is_file():
            return {"ssl_ca": ca_path, "ssl_verify_cert": True, "ssl_verify_identity": True}
        return {"ssl_disabled": False}

    @contextmanager
    def _connection(self, *, include_db: bool = True, dictionary: bool = False) -> Iterator[tuple[Any, Any]]:
        if mysql is None:
            raise RuntimeError("mysql-connector-python not installed.")
        cfg: dict[str, Any] = {
            "host": CONFIG.mysql_host, "port": CONFIG.mysql_port,
            "user": CONFIG.mysql_user, "password": CONFIG.mysql_password,
            "connection_timeout": 8,
            **self._ssl_kwargs(),
        }
        if include_db:
            cfg["database"] = CONFIG.mysql_database
        conn = mysql.connector.connect(**cfg)
        cursor = conn.cursor(dictionary=dictionary)
        try:
            yield conn, cursor
        finally:
            cursor.close()
            conn.close()

    def health_check(self) -> DatabaseStatus:
        if not self.driver_installed:
            return DatabaseStatus(False, False, "Driver missing (install mysql-connector-python). Offline mode.", CONFIG.mysql_database, CONFIG.mysql_host)
        if not CONFIG.mysql_password or CONFIG.mysql_password.startswith("your_"):
            return DatabaseStatus(False, True, "MySQL/TiDB credentials not set in .env. Offline mode.", CONFIG.mysql_database, CONFIG.mysql_host)
        try:
            with self._connection(include_db=True):
                return DatabaseStatus(True, True, f"Connected to {CONFIG.mysql_host} ({CONFIG.mysql_database}).", CONFIG.mysql_database, CONFIG.mysql_host)
        except Exception as exc:
            return DatabaseStatus(False, True, f"Database unreachable ({type(exc).__name__}). Offline mode.", CONFIG.mysql_database, CONFIG.mysql_host)

    def initialize_schema(self) -> bool:
        if not self.health_check().available:
            return False
        try:
            try:
                with self._connection(include_db=False) as (conn, cur):
                    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{CONFIG.mysql_database}` CHARACTER SET utf8mb4")
                    conn.commit()
            except Exception:
                # Managed cloud roles often restrict CREATE DATABASE and pre-create it
                pass
            with self._connection() as (conn, cur):
                for sql in SCHEMA_SQL:
                    cur.execute(sql)
                conn.commit()
            return True
        except Exception as exc:
            logger.warning("MySQL schema init skipped reason=%s", type(exc).__name__)
            return False

    def get_existing_hashes(self) -> dict[str, str]:
        if not self.health_check().available:
            return {}
        try:
            with self._connection() as (_conn, cur):
                cur.execute("SELECT sha256_hash, document_id FROM documents WHERE duplicate_status = 'Unique'")
                return {str(h): str(doc_id) for h, doc_id in cur.fetchall()}
        except Exception:
            return {}

    def save_batch_results(self, batch_id: str, records: list[ProcessedDocumentRecord], *, created_at: str) -> dict[str, Any]:
        if not self.initialize_schema():
            return {"saved": False, "reason": "MySQL unavailable; kept in memory and Excel report.", "rows_inserted": 0}
        try:
            with self._connection() as (conn, cur):
                try:
                    cur.execute(
                        "INSERT INTO processing_batches VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (
                            batch_id, len(records),
                            sum(1 for r in records if r.extraction_status == "success"),
                            sum(1 for r in records if r.extraction_status == "failed"),
                            sum(1 for r in records if r.duplicate_status != "Unique"),
                            sum(1 for r in records if r.needs_manual_review),
                            created_at,
                        ),
                    )
                    for r in records:
                        cur.execute(
                            "INSERT INTO documents VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (
                                r.document_id, batch_id, r.filename[:255], r.doc_format, r.sha256_hash,
                                r.extraction_method, r.extraction_status, r.page_count, int(r.ocr_used),
                                r.ocr_confidence, r.category, r.classification_confidence, r.validation_status,
                                r.duplicate_status, r.duplicate_of_id, r.confidence_score, int(r.needs_manual_review), r.processed_at,
                            ),
                        )
                        cur.execute(
                            "INSERT INTO extracted_data VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (
                                r.document_id, r.document_type, json.dumps(r.names), json.dumps(r.emails),
                                json.dumps(r.phone_numbers), json.dumps(r.important_dates), json.dumps(r.reference_numbers),
                                r.invoice_number, json.dumps(r.key_information), r.summary, r.ai_status, r.model_used, r.total_tokens,
                            ),
                        )
                        for i in r.issues:
                            cur.execute(
                                "INSERT INTO validation_errors (document_id,severity,error_code,field_name,message,review_action) VALUES (%s,%s,%s,%s,%s,%s)",
                                (i.document_id, i.severity, i.error_code, i.field_name, i.message, i.review_action),
                            )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            logger.info("Saved batch_id=%s rows=%d to MySQL", batch_id, len(records))
            return {"saved": True, "reason": "Saved to MySQL.", "rows_inserted": len(records)}
        except Exception as exc:
            logger.warning("MySQL save failed reason=%s", type(exc).__name__)
            return {"saved": False, "reason": f"MySQL write failed ({type(exc).__name__}).", "rows_inserted": 0}

    def list_recent_documents(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.health_check().available:
            return []
        try:
            with self._connection(dictionary=True) as (_conn, cur):
                cur.execute(
                    "SELECT document_id, filename, doc_format, category, extraction_method, extraction_status, "
                    "validation_status, duplicate_status, confidence_score, needs_manual_review, processed_at "
                    "FROM documents ORDER BY processed_at DESC LIMIT %s",
                    (int(limit),),
                )
                rows = cur.fetchall()
                for row in rows:
                    if row.get("confidence_score") is not None:
                        row["confidence_score"] = float(row["confidence_score"])
                    if "needs_manual_review" in row:
                        row["needs_manual_review"] = bool(row["needs_manual_review"])
                return rows
        except Exception:
            return []

    def get_document_details(self, document_id: str) -> dict[str, Any] | None:
        if not self.health_check().available:
            return None
        try:
            with self._connection(dictionary=True) as (_conn, cur):
                cur.execute(
                    "SELECT d.*, e.document_type, e.names_json, e.emails_json, e.phone_numbers_json, "
                    "e.important_dates_json, e.reference_numbers_json, e.invoice_number, "
                    "e.key_information_json, e.summary, e.ai_status, e.model_used, e.total_tokens "
                    "FROM documents d LEFT JOIN extracted_data e ON d.document_id = e.document_id "
                    "WHERE d.document_id = %s",
                    (document_id,),
                )
                doc = cur.fetchone()
                if not doc:
                    return None
                cur.execute(
                    "SELECT document_id, severity, error_code, field_name, message, review_action "
                    "FROM validation_errors WHERE document_id = %s",
                    (document_id,),
                )
                issues = cur.fetchall()

            def _j(val: Any, default: Any) -> Any:
                if val is None:
                    return default
                return json.loads(val) if isinstance(val, str) else val

            return {
                "document_id": doc["document_id"],
                "filename": doc["filename"],
                "doc_format": doc["doc_format"],
                "sha256_hash": doc["sha256_hash"],
                "extraction_method": doc["extraction_method"],
                "extraction_status": doc["extraction_status"],
                "page_count": doc.get("page_count", 0),
                "word_count": 0,
                "ocr_used": bool(doc.get("ocr_used")),
                "ocr_confidence": float(doc["ocr_confidence"]) if doc.get("ocr_confidence") is not None else None,
                "category": doc["category"],
                "classification_confidence": float(doc["classification_confidence"]) if doc.get("classification_confidence") is not None else 0.0,
                "classification_method": "mysql",
                "validation_status": doc["validation_status"],
                "duplicate_status": doc["duplicate_status"],
                "duplicate_of_id": doc.get("duplicate_of_id"),
                "confidence_score": float(doc["confidence_score"]) if doc.get("confidence_score") is not None else 0.0,
                "needs_manual_review": bool(doc.get("needs_manual_review")),
                "processed_at": doc.get("processed_at"),
                "document_type": doc.get("document_type"),
                "names": _j(doc.get("names_json"), []),
                "emails": _j(doc.get("emails_json"), []),
                "phone_numbers": _j(doc.get("phone_numbers_json"), []),
                "important_dates": _j(doc.get("important_dates_json"), []),
                "reference_numbers": _j(doc.get("reference_numbers_json"), []),
                "invoice_number": doc.get("invoice_number"),
                "key_information": _j(doc.get("key_information_json"), {}),
                "summary": doc.get("summary"),
                "ai_status": doc.get("ai_status"),
                "model_used": doc.get("model_used"),
                "total_tokens": doc.get("total_tokens") or 0,
                "issues": [{"filename": doc["filename"], **i} for i in issues],
            }
        except Exception:
            return None

    def delete_document(self, document_id: str) -> bool:
        if not self.health_check().available:
            return False
        try:
            with self._connection() as (conn, cur):
                for table in ("validation_errors", "extracted_data", "documents"):
                    cur.execute(f"DELETE FROM {table} WHERE document_id = %s", (document_id,))
                conn.commit()
            return True
        except Exception as exc:
            logger.warning("MySQL delete failed reason=%s", type(exc).__name__)
            return False

    def clear_all_documents(self) -> bool:
        if not self.health_check().available:
            return False
        try:
            with self._connection() as (conn, cur):
                for table in ("validation_errors", "extracted_data", "documents", "processing_batches"):
                    cur.execute(f"DELETE FROM {table}")
                conn.commit()
            return True
        except Exception as exc:
            logger.warning("MySQL clear failed reason=%s", type(exc).__name__)
            return False
