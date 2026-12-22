import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Copy,
  Database,
  Download,
  Eye,
  FileSpreadsheet,
  FileText,
  History,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  UploadCloud,
  XCircle,
} from "lucide-react";
import {
  clearAllHistory,
  deleteDocument,
  fetchDocumentDetails,
  fetchHealth,
  fetchHistory,
  fetchSamples,
  getExcelDownloadUrl,
  processSampleBatch,
  processUploadedBatch,
} from "./api";
import DocumentDetailModal from "./components/DocumentDetailModal";

const ACCEPTED_TYPES = ".pdf,.docx,.txt,.jpg,.jpeg,.png";

const CATEGORIES = [
  "All",
  "Invoices",
  "Resumes",
  "Contracts",
  "Legal notices",
  "Reports",
  "Other documents",
];

const STATUS_OPTIONS = ["All", "Valid", "Needs Review", "Invalid", "Failed"];

function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function HealthPill({ label, active, title }) {
  return (
    <div
      className={`health-pill ${active ? "health-on" : "health-off"}`}
      title={title}
    >
      <span className="health-dot" />
      <span>{label}</span>
    </div>
  );
}

export default function App() {
  const [health, setHealth] = useState(null);
  const [sampleCount, setSampleCount] = useState(0);
  const [history, setHistory] = useState({ source: "session", items: [] });

  const [selectedFiles, setSelectedFiles] = useState([]);
  const [isDragging, setIsDragging] = useState(false);
  const options = {
    enableOcr: true,
    useOfflineFallback: true,
    persistToDb: true,
  };

  const [processing, setProcessing] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [activeTab, setActiveTab] = useState("extracted");
  const [searchQuery, setSearchQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("All");
  const [statusFilter, setStatusFilter] = useState("All");
  const [selectedRecord, setSelectedRecord] = useState(null);

  const fileInputRef = useRef(null);

  const refreshSystemState = async () => {
    try {
      const [h, s, hist] = await Promise.all([
        fetchHealth(),
        fetchSamples(),
        fetchHistory(),
      ]);
      setHealth(h);
      setSampleCount(s.count || 0);
      setHistory(hist);
    } catch {
      setError(
        "Backend API is unreachable. Start FastAPI with `uvicorn app:app --reload --port 8000`."
      );
    }
  };

  useEffect(() => {
    refreshSystemState();
  }, []);

  const addFiles = (incoming) => {
    const list = Array.from(incoming || []);
    if (!list.length) return;
    setSelectedFiles((prev) => {
      const existingKeys = new Set(prev.map((f) => `${f.name}-${f.size}-${f.lastModified}`));
      const unique = list.filter(
        (f) => !existingKeys.has(`${f.name}-${f.size}-${f.lastModified}`)
      );
      return [...prev, ...unique];
    });
    setError("");
  };

  const removeFile = (index) => {
    setSelectedFiles((prev) => prev.filter((_, idx) => idx !== index));
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setIsDragging(false);
    addFiles(e.dataTransfer.files);
  };

  const runBatch = async () => {
    if (selectedFiles.length === 0) {
      setError("Upload one or more documents, or click 'Run Sample Demo'.");
      return;
    }
    setProcessing(true);
    setError("");
    setNotice("");
    try {
      const data = await processUploadedBatch(selectedFiles, options);
      setResult(data);
      setActiveTab("extracted");
      setNotice(
        `Processed ${data.kpis.total_submitted} document(s) via ${
          data.mode_used === "openai" ? "OpenAI API" : "offline fallback"
        }. Excel report is ready.`
      );
      const hist = await fetchHistory();
      setHistory(hist);
    } catch (err) {
      setError(err.message || "Failed to process documents.");
    } finally {
      setProcessing(false);
    }
  };

  const runSampleDemo = async () => {
    setProcessing(true);
    setError("");
    setNotice("");
    try {
      const data = await processSampleBatch(options);
      setResult(data);
      setActiveTab("extracted");
      setNotice(
        `Sample demo finished: ${data.kpis.accepted} processed, ${data.kpis.duplicate_count} duplicate(s), ${data.kpis.validation_issue_count} QA issue(s).`
      );
      const hist = await fetchHistory();
      setHistory(hist);
    } catch (err) {
      setError(err.message || "Sample demo failed.");
    } finally {
      setProcessing(false);
    }
  };

  const filteredRecords = useMemo(() => {
    if (!result?.records) return [];
    const q = searchQuery.trim().toLowerCase();
    return result.records.filter((r) => {
      if (categoryFilter !== "All" && r.category !== categoryFilter) return false;
      if (statusFilter !== "All" && r.validation_status !== statusFilter) return false;
      if (!q) return true;
      const haystack = [
        r.document_id,
        r.filename,
        r.category,
        r.invoice_number,
        ...(r.names || []),
        ...(r.emails || []),
        ...(r.reference_numbers || []),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [result, searchQuery, categoryFilter, statusFilter]);

  const combinedErrors = useMemo(() => {
    if (!result) return [];
    const rejectedRows = (result.rejected || []).map((rej) => ({
      document_id: "REJECTED",
      filename: rej.original_filename,
      severity: "ERROR",
      error_code: rej.error_code,
      field_name: "upload_validation",
      message: rej.error_message,
      review_action: "Replace with a valid supported file under size limit.",
    }));
    return [...rejectedRows, ...(result.issues || [])];
  }, [result]);

  const maxCategoryCount = useMemo(() => {
    if (!result?.category_breakdown?.length) return 1;
    return Math.max(1, ...result.category_breakdown.map((c) => c.count));
  }, [result]);

  const kpis = result?.kpis;

  // Fallback KPIs from MySQL/session history when no active batch is loaded yet
  const historyKpis = useMemo(() => {
    const items = history.items || [];
    if (!items.length) return null;
    return {
      total_submitted: items.length,
      successful_extractions: items.filter((i) => i.extraction_status === "success").length,
      failed_extractions: items.filter((i) => i.extraction_status === "failed").length,
      valid_count: items.filter((i) => i.validation_status === "Valid").length,
      duplicate_count: items.filter((i) => i.duplicate_status && i.duplicate_status !== "Unique").length,
      needs_review_count: items.filter((i) => i.needs_manual_review).length,
      ocr_used_count: items.filter((i) => String(i.extraction_method || "").includes("ocr")).length,
      average_confidence: (
        items.reduce((acc, i) => acc + (Number(i.confidence_score) || 0), 0) / items.length
      ).toFixed(1),
      rejected: 0,
      validation_issue_count: 0,
    };
  }, [history.items]);

  const activeKpis = kpis || historyKpis;

  return (
    <div className="app-shell">
      {/* Header */}
      <header className="top-header">
        <div className="brand-group">
          <div className="brand-logo">
            <Layers size={22} />
          </div>
          <div>
            <h1>DocuFlow AI</h1>
            <p className="brand-subtitle">
              Universal Document Processing, OCR &amp; Excel Automation
            </p>
          </div>
        </div>

        <div className="header-right">
          {health && (
            <div className="health-strip">
              <HealthPill
                label="Tesseract OCR"
                active={health.ocr?.tesseract_available}
                title={health.ocr?.tesseract_path || "Not found"}
              />
              <HealthPill
                label="OpenAI API"
                active={health.openai?.configured}
                title={
                  health.openai?.configured
                    ? `Model: ${health.openai.model}`
                    : "Not set in .env — offline fallback available"
                }
              />
              <HealthPill
                label="MySQL"
                active={health.database?.available}
                title={health.database?.message || "Offline"}
              />
            </div>
          )}
          <button
            type="button"
            className="btn btn-ghost"
            onClick={refreshSystemState}
            title="Refresh system health"
          >
            <RefreshCw size={15} />
          </button>
          {result && (
            <a
              href={getExcelDownloadUrl(result.batch_id)}
              className="btn btn-success"
              download
            >
              <FileSpreadsheet size={16} />
              <span>Download Excel</span>
              <Download size={14} />
            </a>
          )}
        </div>
      </header>

      <main className="main-container">
        {/* Alerts */}
        {error && (
          <div className="banner banner-error" role="alert">
            <AlertCircle size={17} />
            <span>{error}</span>
          </div>
        )}
        {notice && (
          <div className="banner banner-info">
            <CheckCircle2 size={17} />
            <span>{notice}</span>
          </div>
        )}

        {/* Upload & Controls Card */}
        <section className="card upload-card">
          <div className="upload-split">
            <div className="upload-left">
              <div className="card-header-compact">
                <div>
                  <h2>Batch Document Upload</h2>
                  <p className="muted small-text">
                    PDF, scanned PDF, Word (.docx), TXT, JPG, PNG
                    {health?.limits ? ` · Max ${health.limits.max_file_size_mb} MB / file` : ""}
                  </p>
                </div>
              </div>

              <div
                className={`dropzone ${isDragging ? "dropzone-active" : ""}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={handleDrop}
                onClick={() => fileInputRef.current?.click()}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
                }}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept={ACCEPTED_TYPES}
                  className="hidden-input"
                  onChange={(e) => {
                    addFiles(e.target.files);
                    e.target.value = "";
                  }}
                />
                <div className="dropzone-icon">
                  <UploadCloud size={24} />
                </div>
                <p className="dropzone-title">
                  Drag &amp; drop documents here, or <span>browse files</span>
                </p>
                <p className="muted small-text">
                  Auto-runs SHA-256 duplicate checks, magic-byte validation &amp; OCR
                </p>
              </div>
            </div>

            <div className="upload-right">
              <div className="action-stack">
                <button
                  type="button"
                  className="btn btn-primary btn-full"
                  onClick={runBatch}
                  disabled={processing || selectedFiles.length === 0}
                >
                  {processing ? (
                    <>
                      <Loader2 size={16} className="spin" />
                      <span>Processing Batch…</span>
                    </>
                  ) : (
                    <>
                      <Play size={16} />
                      <span>Process Selected ({selectedFiles.length})</span>
                    </>
                  )}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-full"
                  onClick={runSampleDemo}
                  disabled={processing || sampleCount === 0}
                >
                  <Sparkles size={16} />
                  <span>Run Sample Demo ({sampleCount})</span>
                </button>
              </div>
            </div>
          </div>

          {selectedFiles.length > 0 && (
            <div className="file-queue">
              <div className="file-queue-header">
                <span className="small-text fw-600">
                  Queued Files ({selectedFiles.length})
                </span>
                <button
                  type="button"
                  className="btn-link"
                  onClick={() => setSelectedFiles([])}
                >
                  Clear all
                </button>
              </div>
              <div className="file-chip-list">
                {selectedFiles.map((file, idx) => (
                  <div key={`${file.name}-${idx}`} className="file-chip">
                    <FileText size={14} />
                    <span className="file-chip-name">{file.name}</span>
                    <span className="muted small-text">{formatBytes(file.size)}</span>
                    <button
                      type="button"
                      className="chip-remove"
                      onClick={(e) => {
                        e.stopPropagation();
                        removeFile(idx);
                      }}
                      aria-label={`Remove ${file.name}`}
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* KPI Cards */}
        {activeKpis && (
          <section className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-top">
                <span>{kpis ? "Total Processed" : "Stored in History"}</span>
                <div className="icon-box icon-box-slate">
                  <FileText size={16} />
                </div>
              </div>
              <div className="kpi-value">{activeKpis.total_submitted}</div>
              <div className="kpi-sub">
                {activeKpis.ocr_used_count} via OCR · Avg QA {activeKpis.average_confidence}%
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-top">
                <span>Successful Extractions</span>
                <div className="icon-box icon-box-green">
                  <CheckCircle2 size={16} />
                </div>
              </div>
              <div className="kpi-value text-green">{activeKpis.successful_extractions}</div>
              <div className="kpi-sub">{activeKpis.valid_count} passed all QA checks</div>
            </div>

            <div className="kpi-card">
              <div className="kpi-top">
                <span>Failed / Rejected</span>
                <div className="icon-box icon-box-red">
                  <XCircle size={16} />
                </div>
              </div>
              <div className="kpi-value text-red">{activeKpis.failed_extractions}</div>
              <div className="kpi-sub">{activeKpis.rejected} rejected at upload</div>
            </div>

            <div className="kpi-card">
              <div className="kpi-top">
                <span>Duplicates Detected</span>
                <div className="icon-box icon-box-indigo">
                  <Copy size={16} />
                </div>
              </div>
              <div className="kpi-value text-indigo">{activeKpis.duplicate_count}</div>
              <div className="kpi-sub">File hash &amp; record fingerprint</div>
            </div>

            <div className="kpi-card">
              <div className="kpi-top">
                <span>Needs Manual Review</span>
                <div className="icon-box icon-box-amber">
                  <ShieldCheck size={16} />
                </div>
              </div>
              <div className="kpi-value text-amber">{activeKpis.needs_review_count}</div>
              <div className="kpi-sub">
                {kpis ? `${activeKpis.validation_issue_count} QA issue(s)` : "Flagged in database"}
              </div>
            </div>
          </section>
        )}

        {/* Distribution Insights */}
        {result && (
          <section className="insights-grid">
            <div className="card">
              <div className="card-header-compact">
                <h3>Document Classification Breakdown</h3>
                <span className="badge badge-method">
                  {result.mode_used === "openai" ? "OpenAI" : "Rule Fallback"}
                </span>
              </div>
              <div className="bar-list">
                {result.category_breakdown.map((item) => {
                  const pct = Math.round((item.count / maxCategoryCount) * 100);
                  return (
                    <div key={item.category} className="bar-row">
                      <span className="bar-label">{item.category}</span>
                      <div className="bar-track">
                        <div
                          className="bar-fill"
                          style={{ width: item.count > 0 ? `${Math.max(pct, 6)}%` : "0%" }}
                        />
                      </div>
                      <span className="bar-count">{item.count}</span>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="card">
              <div className="card-header-compact">
                <h3>Extraction Pipeline Summary</h3>
                <span className="mono small-text muted">{result.batch_id}</span>
              </div>
              <div className="method-grid">
                {result.method_breakdown.map((m) => (
                  <div key={m.method} className="method-tile">
                    <span className="mono small-text">{m.method}</span>
                    <strong>{m.count}</strong>
                  </div>
                ))}
              </div>
              <div className="db-note">
                <Database size={14} />
                <span>
                  {result.db_result?.saved
                    ? `Saved ${result.db_result.rows_inserted} row(s) to MySQL.`
                    : result.db_result?.reason || "Excel report generated locally."}
                </span>
              </div>
            </div>
          </section>
        )}

        {/* Results Tabs */}
        <section className="card results-card">
          <div className="tabs-header">
            <div className="tabs-list" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "extracted"}
                className={`tab-btn ${activeTab === "extracted" ? "tab-active" : ""}`}
                onClick={() => setActiveTab("extracted")}
              >
                <FileText size={15} />
                <span>Extracted Data</span>
                <span className="tab-count">{result?.records?.length || 0}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "errors"}
                className={`tab-btn ${activeTab === "errors" ? "tab-active" : ""}`}
                onClick={() => setActiveTab("errors")}
              >
                <AlertTriangle size={15} />
                <span>Validation Errors</span>
                <span className="tab-count">{combinedErrors.length}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "duplicates"}
                className={`tab-btn ${activeTab === "duplicates" ? "tab-active" : ""}`}
                onClick={() => setActiveTab("duplicates")}
              >
                <Copy size={15} />
                <span>Duplicate Records</span>
                <span className="tab-count">{result?.duplicates?.length || 0}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "history"}
                className={`tab-btn ${activeTab === "history" ? "tab-active" : ""}`}
                onClick={() => setActiveTab("history")}
              >
                <History size={15} />
                <span>History</span>
                <span className="tab-count">{history.items?.length || 0}</span>
              </button>
            </div>

            {activeTab === "extracted" && result && (
              <div className="filters-row">
                <div className="search-box">
                  <Search size={14} />
                  <input
                    type="text"
                    placeholder="Search filename, name, email, invoice..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                  />
                </div>
                <select
                  value={categoryFilter}
                  onChange={(e) => setCategoryFilter(e.target.value)}
                  aria-label="Filter by category"
                >
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c === "All" ? "All Categories" : c}
                    </option>
                  ))}
                </select>
                <select
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  aria-label="Filter by validation status"
                >
                  {STATUS_OPTIONS.map((s) => (
                    <option key={s} value={s}>
                      {s === "All" ? "All Statuses" : s}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Tab 1: Extracted Data */}
          {activeTab === "extracted" && (
            <div className="table-wrap">
              {!result ? (
                <div className="empty-state">
                  <FileSpreadsheet size={34} className="muted" />
                  <h3>No batch processed yet</h3>
                  <p className="muted">
                    Upload your own documents above or click{" "}
                    <strong>Run Sample Demo</strong> to inspect digital PDF, scanned OCR,
                    DOCX, TXT, duplicate detection, and Excel automation end-to-end.
                  </p>
                </div>
              ) : filteredRecords.length === 0 ? (
                <div className="empty-state">
                  <Trash2 size={28} className="muted" />
                  <h3>No matching documents</h3>
                  <p className="muted">Try clearing your search or filter selections.</p>
                </div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Document</th>
                      <th>Category</th>
                      <th>Method</th>
                      <th>Extracted Names</th>
                      <th>Email / Phone</th>
                      <th>Invoice / Ref</th>
                      <th>QA Score</th>
                      <th>Validation</th>
                      <th>Duplicate</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRecords.map((rec) => (
                      <tr
                        key={rec.document_id}
                        className="clickable-row"
                        onClick={() => setSelectedRecord(rec)}
                      >
                        <td>
                          <div className="cell-primary">{rec.filename}</div>
                          <div className="mono small-text muted">{rec.document_id}</div>
                        </td>
                        <td>
                          <span className="badge badge-category">{rec.category}</span>
                        </td>
                        <td>
                          <span className="badge badge-method">{rec.extraction_method}</span>
                        </td>
                        <td>
                          {rec.names?.length ? rec.names.slice(0, 2).join(", ") : <span className="muted-null">null</span>}
                        </td>
                        <td className="small-text">
                          {rec.emails?.[0] || rec.phone_numbers?.[0] || (
                            <span className="muted-null">null</span>
                          )}
                          {rec.emails?.length > 0 && rec.phone_numbers?.length > 0 && (
                            <div className="muted">{rec.phone_numbers[0]}</div>
                          )}
                        </td>
                        <td className="mono small-text">
                          {rec.invoice_number || rec.reference_numbers?.[0] || (
                            <span className="muted-null">null</span>
                          )}
                        </td>
                        <td>
                          <div className="score-cell">
                            <span>{rec.confidence_score}%</span>
                            <div className="mini-track">
                              <div
                                className="mini-fill"
                                style={{ width: `${Math.min(100, rec.confidence_score)}%` }}
                              />
                            </div>
                          </div>
                        </td>
                        <td>
                          <span
                            className={`badge badge-status-${rec.validation_status
                              .toLowerCase()
                              .replace(/\s+/g, "-")}`}
                          >
                            {rec.validation_status}
                          </span>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              rec.duplicate_status === "Unique"
                                ? "badge-unique"
                                : "badge-duplicate"
                            }`}
                          >
                            {rec.duplicate_status}
                          </span>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn-icon"
                            title="Inspect extracted details"
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedRecord(rec);
                            }}
                          >
                            <Eye size={16} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          {/* Tab 2: Validation Errors */}
          {activeTab === "errors" && (
            <div className="table-wrap">
              {combinedErrors.length === 0 ? (
                <div className="empty-state">
                  <CheckCircle2 size={32} className="text-green" />
                  <h3>Zero validation issues</h3>
                  <p className="muted">
                    Upload documents with missing fields or malformed emails/phones to see QA flagging in action.
                  </p>
                </div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Document ID</th>
                      <th>Filename</th>
                      <th>Severity</th>
                      <th>Error Code</th>
                      <th>Field</th>
                      <th>Message</th>
                      <th>Recommended Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {combinedErrors.map((issue, idx) => (
                      <tr key={`${issue.document_id}-${issue.error_code}-${idx}`}>
                        <td className="mono small-text">{issue.document_id}</td>
                        <td className="cell-primary">{issue.filename}</td>
                        <td>
                          <span className={`badge badge-sev-${issue.severity.toLowerCase()}`}>
                            {issue.severity}
                          </span>
                        </td>
                        <td className="mono small-text">{issue.error_code}</td>
                        <td className="mono small-text">{issue.field_name}</td>
                        <td>{issue.message}</td>
                        <td className="muted small-text">{issue.review_action}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          {/* Tab 3: Duplicate Records */}
          {activeTab === "duplicates" && (
            <div className="table-wrap">
              {!result?.duplicates?.length ? (
                <div className="empty-state">
                  <Copy size={32} className="muted" />
                  <h3>No duplicates detected</h3>
                  <p className="muted">
                    Both exact SHA-256 file hashes and business-key record duplicates are flagged automatically.
                  </p>
                </div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Document ID</th>
                      <th>Filename</th>
                      <th>Duplicate Type</th>
                      <th>Original Document ID</th>
                      <th>Match Basis</th>
                      <th>SHA-256 Prefix</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.duplicates.map((dup) => (
                      <tr key={`${dup.document_id}-${dup.duplicate_of_id}`}>
                        <td className="mono small-text">{dup.document_id}</td>
                        <td className="cell-primary">{dup.filename}</td>
                        <td>
                          <span className="badge badge-duplicate">{dup.duplicate_type}</span>
                        </td>
                        <td className="mono small-text">{dup.duplicate_of_id}</td>
                        <td>{dup.match_basis}</td>
                        <td className="mono small-text">{dup.sha256_prefix}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          {/* Tab 4: History */}
          {activeTab === "history" && (
            <div className="table-wrap">
              <div className="history-meta" style={{ justifyContent: "space-between" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "7px" }}>
                  <Database size={14} />
                  <span>
                    Source:{" "}
                    <strong>
                      {history.source === "mysql" ? "MySQL Database" : "Current Session Memory"}
                    </strong>
                  </span>
                </div>
                {history.items?.length > 0 && (
                  <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                    <a href="/api/history/excel" className="btn btn-success" download style={{ padding: "5px 12px", fontSize: "12.5px" }}>
                      <FileSpreadsheet size={14} />
                      <span>Export History (Excel)</span>
                      <Download size={13} />
                    </a>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "5px 12px", fontSize: "12.5px", color: "#dc2626", borderColor: "#fecaca" }}
                      onClick={async () => {
                        if (!window.confirm("Delete ALL stored history records permanently?")) return;
                        try {
                          await clearAllHistory();
                          setHistory((prev) => ({ ...prev, items: [] }));
                          setResult(null);
                          setSelectedRecord(null);
                          setNotice("All stored history deleted.");
                        } catch (err) {
                          setError(err.message || "Failed to clear history.");
                        }
                      }}
                    >
                      <Trash2 size={14} />
                      <span>Clear All</span>
                    </button>
                  </div>
                )}
              </div>
              {!history.items?.length ? (
                <div className="empty-state">
                  <History size={32} className="muted" />
                  <h3>No processing history yet</h3>
                  <p className="muted">Processed batches will appear here automatically.</p>
                </div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Document ID</th>
                      <th>Filename</th>
                      <th>Category</th>
                      <th>Method</th>
                      <th>Validation</th>
                      <th>Duplicate</th>
                      <th>Processed At (UTC)</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {history.items.map((item) => (
                      <tr
                        key={item.document_id}
                        className="clickable-row"
                        onClick={async () => {
                          try {
                            const full = await fetchDocumentDetails(item.document_id);
                            setSelectedRecord(full);
                          } catch (err) {
                            setError(err.message || "Could not load document details.");
                          }
                        }}
                      >
                        <td className="mono small-text">{item.document_id}</td>
                        <td className="cell-primary">{item.filename}</td>
                        <td>
                          <span className="badge badge-category">{item.category}</span>
                        </td>
                        <td>
                          <span className="badge badge-method">{item.extraction_method}</span>
                        </td>
                        <td>
                          <span
                            className={`badge badge-status-${String(item.validation_status || "")
                              .toLowerCase()
                              .replace(/\s+/g, "-")}`}
                          >
                            {item.validation_status}
                          </span>
                        </td>
                        <td>{item.duplicate_status}</td>
                        <td className="mono small-text muted">{item.processed_at}</td>
                        <td>
                          <div style={{ display: "flex", alignItems: "center", gap: "4px" }}>
                            <Eye size={16} className="muted" />
                            <button
                              type="button"
                              className="btn-icon"
                              title="Delete document"
                              style={{ color: "#dc2626" }}
                              onClick={async (e) => {
                                e.stopPropagation();
                                if (!window.confirm(`Delete "${item.filename}"?`)) return;
                                try {
                                  await deleteDocument(item.document_id);
                                  setHistory((prev) => ({
                                    ...prev,
                                    items: prev.items.filter((x) => x.document_id !== item.document_id),
                                  }));
                                  if (selectedRecord?.document_id === item.document_id) setSelectedRecord(null);
                                  setNotice(`Deleted ${item.filename}.`);
                                } catch (err) {
                                  setError(err.message || "Failed to delete document.");
                                }
                              }}
                            >
                              <Trash2 size={15} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </section>
      </main>

      <DocumentDetailModal
        record={selectedRecord}
        onClose={() => setSelectedRecord(null)}
      />
    </div>
  );
}
