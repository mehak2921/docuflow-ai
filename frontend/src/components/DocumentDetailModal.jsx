import React from "react";
import { X, AlertTriangle, CheckCircle2, FileText, Copy, ExternalLink } from "lucide-react";
import { getDocumentFileUrl } from "../api";

function FieldGroup({ label, values }) {
  if (!values || values.length === 0) {
    return (
      <div className="detail-field">
        <span className="detail-label">{label}</span>
        <span className="muted-null">null</span>
      </div>
    );
  }
  return (
    <div className="detail-field">
      <span className="detail-label">{label}</span>
      <div className="chip-row">
        {values.map((val, idx) => (
          <span key={`${val}-${idx}`} className="chip chip-neutral">
            {val}
          </span>
        ))}
      </div>
    </div>
  );
}

export default function DocumentDetailModal({ record, onClose }) {
  if (!record) return null;

  const keyInfoEntries = Object.entries(record.key_information || {});

  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <div
        className="modal-drawer"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={`Details for ${record.filename}`}
      >
        <div className="modal-header">
          <div className="modal-title-group">
            <div className="icon-box icon-box-blue">
              <FileText size={18} />
            </div>
            <div>
              <h3>{record.filename}</h3>
              <p className="mono small-text">{record.document_id}</p>
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <a
              href={getDocumentFileUrl(record.document_id, record.filename)}
              target="_blank"
              rel="noreferrer"
              className="btn btn-secondary"
              style={{ padding: "6px 11px", fontSize: "12.5px" }}
            >
              <ExternalLink size={14} />
              <span>View File</span>
            </a>
            <button
              type="button"
              className="btn-icon"
              onClick={onClose}
              aria-label="Close detail panel"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="modal-body">
          <div className="detail-badges">
            <span className="badge badge-category">{record.category}</span>
            <span className={`badge badge-status-${record.validation_status.toLowerCase().replace(/\s+/g, "-")}`}>
              {record.validation_status}
            </span>
            {record.duplicate_status !== "Unique" && (
              <span className="badge badge-duplicate">
                <Copy size={12} /> {record.duplicate_status}
              </span>
            )}
            <span className="badge badge-method">{record.extraction_method}</span>
          </div>

          <div className="confidence-grid">
            <div className="mini-stat">
              <span className="detail-label">Composite QA Score</span>
              <div className="mini-stat-value">{record.confidence_score}%</div>
              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{ width: `${Math.min(100, record.confidence_score)}%` }}
                />
              </div>
            </div>
            <div className="mini-stat">
              <span className="detail-label">OCR Confidence</span>
              <div className="mini-stat-value">
                {record.ocr_confidence !== null && record.ocr_confidence !== undefined
                  ? `${record.ocr_confidence}%`
                  : "N/A"}
              </div>
              <span className="small-text muted">
                {record.ocr_used ? "Tesseract OCR applied" : "Direct text extraction"}
              </span>
            </div>
            <div className="mini-stat">
              <span className="detail-label">Classification</span>
              <div className="mini-stat-value">
                {Math.round((record.classification_confidence || 0) * 100)}%
              </div>
              <span className="small-text muted">{record.classification_method}</span>
            </div>
          </div>

          <section className="detail-section">
            <h4>Summary</h4>
            <p className="summary-text">
              {record.summary || "No summary extracted for this document."}
            </p>
          </section>

          <section className="detail-section">
            <h4>Structured Extracted Fields</h4>
            <div className="detail-grid">
              <div className="detail-field">
                <span className="detail-label">Document Type</span>
                <span>{record.document_type || <em className="muted-null">null</em>}</span>
              </div>
              <div className="detail-field">
                <span className="detail-label">Invoice Number</span>
                <span className="mono">
                  {record.invoice_number || <em className="muted-null">null</em>}
                </span>
              </div>
              <FieldGroup label="Names / Organizations" values={record.names} />
              <FieldGroup label="Email Addresses" values={record.emails} />
              <FieldGroup label="Phone Numbers" values={record.phone_numbers} />
              <FieldGroup label="Important Dates" values={record.important_dates} />
              <FieldGroup label="Reference Numbers" values={record.reference_numbers} />
            </div>
          </section>

          {keyInfoEntries.length > 0 && (
            <section className="detail-section">
              <h4>Key Information</h4>
              <div className="kv-list">
                {keyInfoEntries.map(([k, v]) => (
                  <div key={k} className="kv-row">
                    <span className="kv-key">{k}</span>
                    <span className="kv-val">{v === null ? "null" : String(v)}</span>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="detail-section">
            <h4>Quality Assurance Checks</h4>
            {record.issues && record.issues.length > 0 ? (
              <div className="issue-stack">
                {record.issues.map((issue, idx) => (
                  <div
                    key={`${issue.error_code}-${idx}`}
                    className={`issue-card issue-${issue.severity.toLowerCase()}`}
                  >
                    <AlertTriangle size={15} />
                    <div>
                      <strong>
                        {issue.severity} · {issue.error_code}
                      </strong>
                      <p>{issue.message}</p>
                      <span className="small-text muted">
                        Action: {issue.review_action}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="issue-ok">
                <CheckCircle2 size={16} />
                <span>All automated validation and format checks passed.</span>
              </div>
            )}
          </section>

          <section className="detail-section">
            <h4>Traceability Metadata</h4>
            <div className="kv-list">
              <div className="kv-row">
                <span className="kv-key">SHA-256 Hash</span>
                <span className="kv-val mono">{record.sha256_hash.slice(0, 24)}…</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Pages / Words</span>
                <span className="kv-val">
                  {record.page_count} page(s) · {record.word_count} words
                </span>
              </div>
              <div className="kv-row">
                <span className="kv-key">AI Engine / Tokens</span>
                <span className="kv-val">
                  {record.model_used || record.ai_status} · {record.total_tokens} tokens
                </span>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
