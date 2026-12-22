-- ==========================================================
-- DocuFlow AI — MySQL / TiDB Cloud Serverless Schema
-- ==========================================================
-- Python (`database.py`) creates these tables automatically on
-- first save, OR you can paste & run this file directly in the
-- TiDB Cloud SQL Editor to inspect/initialize them yourself.
-- ==========================================================

CREATE TABLE IF NOT EXISTS processing_batches (
    batch_id VARCHAR(64) PRIMARY KEY,
    total_documents INT NOT NULL,
    successful_extractions INT NOT NULL,
    failed_extractions INT NOT NULL,
    duplicate_count INT NOT NULL,
    needs_review_count INT NOT NULL,
    created_at VARCHAR(40) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS documents (
    document_id VARCHAR(64) PRIMARY KEY,
    batch_id VARCHAR(64),
    filename VARCHAR(255) NOT NULL,
    doc_format VARCHAR(32) NOT NULL,
    sha256_hash CHAR(64) NOT NULL,
    extraction_method VARCHAR(32) NOT NULL,
    extraction_status VARCHAR(32) NOT NULL,
    page_count INT NOT NULL DEFAULT 0,
    ocr_used TINYINT(1) NOT NULL DEFAULT 0,
    ocr_confidence DECIMAL(5,2),
    category VARCHAR(64) NOT NULL,
    classification_confidence DECIMAL(4,2),
    validation_status VARCHAR(32) NOT NULL,
    duplicate_status VARCHAR(32) NOT NULL,
    duplicate_of_id VARCHAR(64),
    confidence_score DECIMAL(5,2),
    needs_manual_review TINYINT(1) NOT NULL DEFAULT 0,
    processed_at VARCHAR(40),
    INDEX idx_sha256 (sha256_hash),
    FOREIGN KEY (batch_id) REFERENCES processing_batches(batch_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS extracted_data (
    document_id VARCHAR(64) PRIMARY KEY,
    document_type VARCHAR(120),
    names_json JSON,
    emails_json JSON,
    phone_numbers_json JSON,
    important_dates_json JSON,
    reference_numbers_json JSON,
    invoice_number VARCHAR(120),
    key_information_json JSON,
    summary TEXT,
    ai_status VARCHAR(32),
    model_used VARCHAR(64),
    total_tokens INT DEFAULT 0,
    FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS validation_errors (
    id INT AUTO_INCREMENT PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL,
    error_code VARCHAR(64) NOT NULL,
    field_name VARCHAR(64) NOT NULL,
    message TEXT NOT NULL,
    review_action TEXT,
    FOREIGN KEY (document_id) REFERENCES documents(document_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ==========================================================
-- Useful Analytics / QA Queries (Run in TiDB SQL Editor)
-- ==========================================================

-- 1. Documents grouped by category and validation status
-- SELECT category, validation_status, COUNT(*) AS total
-- FROM documents
-- GROUP BY category, validation_status
-- ORDER BY category;

-- 2. Duplicate audit log
-- SELECT document_id, filename, duplicate_status, duplicate_of_id, processed_at
-- FROM documents
-- WHERE duplicate_status <> 'Unique'
-- ORDER BY processed_at DESC;

-- 3. Most common validation errors
-- SELECT error_code, severity, COUNT(*) AS occurrences
-- FROM validation_errors
-- GROUP BY error_code, severity
-- ORDER BY occurrences DESC;
