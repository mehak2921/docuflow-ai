# DocuFlow AI — Universal Document Processing & Automation System

An industry-oriented, modular Python + FastAPI + **React** full-stack application that ingests multi-format documents, runs direct extraction and **Tesseract OCR**, extracts structured JSON using the **OpenAI API**, classifies documents, validates data quality, stores results in **MySQL**, and generates formatted **4-sheet Excel reports**.

Designed to showcase Python automation, OCR pipelines, structured LLM extraction, data quality assurance, database design, REST APIs, and modern React dashboard engineering.

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Dashboard\n(frontend/)"] <-->|REST / JSON & XLSX| API["Starlette ASGI API\n(app.py)"]
    API --> P["Pipeline Orchestrator\n(pipeline.py)"]
    P --> M1["document_loader.py\n(Format, Size, Magic Bytes, SHA-256)"]
    M1 --> M2["pdf_extractor.py\n(PyMuPDF / DOCX / TXT)"]
    M2 --> D{"Scanned PDF\nor Image?"}
    D -- Yes --> M2B["ocr_processor.py\n(Tesseract / OCRmyPDF)"]
    D -- No --> TXT["Normalized Text"]
    M2B --> TXT
    TXT --> M3["openai_extractor.py\n(Structured JSON + Grounding)"]
    M3 --> M4["document_classifier.py\n(6 Categories)"]
    M4 --> M5["data_validator.py\n(Regex QA + Duplicate Records)"]
    M5 --> M6A["database.py\n(MySQL)"]
    M5 --> M6B["excel_report.py\n(4-Sheet OpenPyXL Report)"]
```

---

## Key Features

- **Multi-Format Upload & Batch Processing**: `.pdf`, scanned `.pdf`, `.docx`, `.txt`, `.jpg`, `.jpeg`, `.png` with extension allowlists, size limits, magic-byte/CRC corruption checks, and path-traversal protection.
- **Hybrid Extraction & Automatic OCR**: Extracts digital PDFs directly via PyMuPDF, detects scanned pages **page-by-page** (mixed PDF support), preprocesses images with Pillow, runs Tesseract OCR with word-level confidence scoring, and supports optional `OCRmyPDF` searchable PDF output.
- **OpenAI Structured JSON Extraction**: Uses `temperature=0.0`, null defaults for missing values, head+tail truncation to minimize token spend, exponential-backoff retries on rate limits/timeouts, and post-extraction grounding checks to flag hallucinations.
- **Document Classification**: Automatically categorizes into `Invoices`, `Resumes`, `Contracts`, `Legal notices`, `Reports`, and `Other documents` (reusing summaries to save tokens).
- **Data Validation & Duplicate QA**: Email/phone regex validation, category-aware missing-field checks, exact SHA-256 file duplicate detection, semantic business-record duplicate fingerprinting, composite confidence score (`0–100`), and manual-review flagging.
- **MySQL Persistence & Graceful Offline Mode**: Normalized schema (`processing_batches`, `documents`, `extracted_data`, `validation_errors`) with parameterized queries and automatic offline degradation if MySQL isn't running.
- **Automated 4-Sheet Excel Report**: Generates styled `.xlsx` workbooks with:
  1. `Extracted Data`
  2. `Validation Errors`
  3. `Duplicate Records`
  4. `Processing Summary` (with KPI metrics, breakdowns, and embedded BarChart)
- **Modern React Dashboard**: Drag-and-drop multi-file uploader, live health pills (Tesseract, OpenAI, MySQL), one-click Sample Demo runner, KPI cards, category distribution bars, searchable/filterable tables, detail slide-over drawer, and Excel download button.

---

## Project Structure

```text
pdf_auto/
├── config.py                     # Env settings & privacy-safe logging
├── document_loader.py            # Module 1: upload, integrity checks, SHA-256 hashing
├── pdf_extractor.py              # Module 2A: PDF/DOCX/TXT extraction & scanned detection
├── ocr_processor.py              # Module 2B: Tesseract OCR & optional OCRmyPDF
├── openai_extractor.py           # Module 3: OpenAI JSON extraction & retries
├── document_classifier.py        # Module 4: 6-category document classification
├── data_validator.py             # Module 5: regex QA, scoring & duplicate records
├── database.py                   # Module 6A: MySQL schema & repository
├── excel_report.py               # Module 6B: 4-sheet OpenPyXL report generator
├── pipeline.py                   # End-to-end orchestrator (+ offline fallback mode)
├── app.py                        # Starlette ASGI backend API & static SPA server
├── frontend/                     # React + Vite dashboard
│   ├── src/App.jsx
│   ├── src/api.js
│   ├── src/components/DocumentDetailModal.jsx
│   └── src/index.css
├── scripts/generate_samples.py   # Sample PDF/DOCX/TXT/PNG generator
├── tests/                        # 37 automated unit & integration tests
├── samples/                      # Bundled non-confidential sample documents
├── outputs/                      # Generated Excel reports (sample included)
├── requirements.txt
└── .env.example
```

---

## Setup & Execution

### 1. Backend Setup (Python)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` with your `OPENAI_API_KEY` and MySQL credentials (optional — the app includes an explicit offline regex/rule fallback and offline DB mode for demos without API keys or MySQL).

Generate sample documents and a sample Excel report (already generated in `samples/` and `outputs/`):

```powershell
python scripts/generate_samples.py
```

Run the FastAPI backend:

```powershell
uvicorn app:app --reload --port 8000
```

Interactive API docs are available at `http://localhost:8000/docs`.

### 2. Frontend Setup (React + Vite)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser. Vite proxies `/api/*` requests directly to FastAPI on port `8000`.

### 3. Production Build (Single-Server Mode)

```powershell
cd frontend
npm run build
cd ..
uvicorn app:app --port 8000
```

FastAPI automatically serves the compiled React app from `frontend/dist` at `http://localhost:8000`.

### 4. Run Automated Tests

```powershell
python -m unittest discover -s tests -v
```

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Status of Tesseract OCR, OpenAI config, MySQL, and limits |
| `GET` | `/api/samples` | Lists bundled sample documents in `samples/` |
| `POST` | `/api/process` | Uploads & processes a batch of documents (`multipart/form-data`) |
| `POST` | `/api/process-samples` | One-click demo run over all files in `samples/` |
| `GET` | `/api/reports/{batch_id}/excel` | Downloads the 4-sheet `.xlsx` report |
| `GET` | `/api/history` | Fetches recent documents from MySQL or session memory |

---

## Security & Privacy Practices

- API keys and DB passwords live strictly in `.env` (gitignored); never hardcoded.
- Logs contain metadata only (`document_id`, format, counts, tokens, error codes) — **never** raw document text, emails, phones, or API keys.
- Magic-byte and ZIP CRC checks validate file integrity before invoking OCR or OpenAI.
- Parameterized SQL queries (`%s`) protect MySQL persistence against SQL injection.
- Filenames and report IDs are sanitized to block path-traversal attacks.

---

## Notes on Optional Dependencies

- **Tesseract OCR**: Required for scanned PDFs and image extraction. Set `TESSERACT_CMD` in `.env` if it is not on your `PATH`.
- **OCRmyPDF**: Optional enhancement for generating searchable PDFs (`pip install ocrmypdf` + Ghostscript on Windows).
- **MySQL**: Optional during local demos; when `mysql-connector-python` and a running MySQL server are configured in `.env`, batches persist automatically and cross-batch duplicate hashing is enabled.
