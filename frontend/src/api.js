const API_BASE = "";

async function parseJsonOrThrow(response) {
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = await response.json();
      if (data?.detail) detail = data.detail;
    } catch {
      // Ignore JSON parse failure
    }
    throw new Error(detail);
  }
  return response.json();
}

export async function fetchHealth() {
  const res = await fetch(`${API_BASE}/api/health`);
  return parseJsonOrThrow(res);
}

export async function fetchSamples() {
  const res = await fetch(`${API_BASE}/api/samples`);
  return parseJsonOrThrow(res);
}

export async function fetchHistory(limit = 50) {
  const res = await fetch(`${API_BASE}/api/history?limit=${limit}`);
  return parseJsonOrThrow(res);
}

export async function processUploadedBatch(files, options) {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  formData.append("enable_ocr", String(options.enableOcr));
  formData.append("use_offline_fallback", String(options.useOfflineFallback));
  formData.append("persist_to_db", String(options.persistToDb));

  const res = await fetch(`${API_BASE}/api/process`, {
    method: "POST",
    body: formData,
  });
  return parseJsonOrThrow(res);
}

export async function processSampleBatch(options) {
  const params = new URLSearchParams({
    enable_ocr: String(options.enableOcr),
    use_offline_fallback: String(options.useOfflineFallback),
    persist_to_db: String(options.persistToDb),
  });
  const res = await fetch(`${API_BASE}/api/process-samples?${params}`, {
    method: "POST",
  });
  return parseJsonOrThrow(res);
}

export function getExcelDownloadUrl(batchId) {
  return `${API_BASE}/api/reports/${encodeURIComponent(batchId)}/excel`;
}

export async function fetchDocumentDetails(documentId) {
  const res = await fetch(`${API_BASE}/api/documents/${encodeURIComponent(documentId)}`);
  return parseJsonOrThrow(res);
}

export function getDocumentFileUrl(documentId, filename) {
  const q = filename ? `?filename=${encodeURIComponent(filename)}` : "";
  return `${API_BASE}/api/documents/${encodeURIComponent(documentId)}/file${q}`;
}

export async function deleteDocument(documentId) {
  const res = await fetch(`${API_BASE}/api/documents/${encodeURIComponent(documentId)}`, {
    method: "DELETE",
  });
  return parseJsonOrThrow(res);
}

export async function clearAllHistory() {
  const res = await fetch(`${API_BASE}/api/history`, {
    method: "DELETE",
  });
  return parseJsonOrThrow(res);
}
