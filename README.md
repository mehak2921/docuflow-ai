# DocuFlow AI — Universal Document Processing & Automation System

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-2563EB?style=for-the-badge)](https://docuflow-ai-0ktf.onrender.com)
[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![React](https://img.shields.io/badge/React-18-61DAFB?style=for-the-badge&logo=react&logoColor=0F172A)](https://react.dev/)
[![MySQL / TiDB](https://img.shields.io/badge/TiDB%20Cloud-MySQL%20Compatible-E30C34?style=for-the-badge&logo=mysql&logoColor=white)](https://tidbcloud.com/)

An industry-oriented, **OOP-structured** full-stack application that ingests multi-format documents, runs direct extraction and **Tesseract OCR**, extracts structured JSON using **OpenAI / OpenRouter** (with automatic regex/rule fallback), classifies documents, validates data quality, stores records in **TiDB Cloud Serverless (MySQL)**, and generates styled **4-sheet Excel reports** — all through a **mobile-friendly React dashboard**.

**Live App:** [https://docuflow-ai-0ktf.onrender.com](https://docuflow-ai-0ktf.onrender.com)

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Dashboard\n(Mobile-Friendly UI)"] <-->|REST / JSON & XLSX| API["Starlette ASGI API\n(app.py)"]
    API --> P["DocumentPipeline Façade\n(pipeline.py)"]
    P --> M1["DocumentLoader\n(Format, Size, Magic Bytes, SHA-256)"]
    M1 --> M2["DocumentExtractor\n(PyMuPDF / DOCX / TXT)"]
    M2 --> D{"Scanned PDF\nor Image?"}
    D -- Yes --> M2B["OCRProcessor\n(Tesseract OCR / OCRmyPDF)"]
    D -- No --> TXT["Normalized Text"]
    M2B --> TXT
    TXT --> M3["OpenAIExtractor\n(OpenRouter / OpenAI JSON + Grounding)"]
    M3 --> M4["DocumentClassifier\n(6 Categories)"]
    M4 --> M5["DataValidator\n(Regex QA + Duplicate Records)"]
    M5 --> M6A["MySQLRepository\n(TiDB Cloud Serverless + TLS)"]
    M5 --> M6B["ExcelReportBuilder\n(4-Sheet OpenPyXL Report)"]
```

---

## Key Features

- **Multi-Format Batch Upload**: Supports `.pdf`, scanned `.pdf`, `.docx`, `.txt`, `.jpg`, `.jpeg`, and `.png` with extension allowlists, size limits (10 MB), magic-byte/ZIP CRC integrity checks, and path-traversal protection.
- **Hybrid Extraction & Automatic OCR**: Extracts digital PDFs directly via PyMuPDF, reads Word paragraphs **and tables** via `python-docx`, detects scanned PDF pages **page-by-page**, preprocesses images with Pillow, and runs **Tesseract OCR** with word-level confidence scoring.
- **AI Structured Extraction (OpenAI / OpenRouter)**: Uses `OPENAI_BASE_URL` (defaults to OpenRouter `openrouter/free`, also works with OpenAI, Groq, or Gemini) with `temperature=0.0`, null defaults, head+tail truncation, exponential-backoff retries, JSON-mode fallback, and grounding checks. Automatically falls back to regex/rule extraction if the API is rate-limited or unavailable.
- **Document Classification**: Categorizes into `Invoices`, `Resumes`, `Contracts`, `Legal notices`, `Reports`, and `Other documents`.
- **Quality Assurance & Duplicate Detection**: Email/phone regex validation, category-aware missing-field rules, exact **SHA-256 file duplicates**, semantic **business-record duplicates** (e.g., matching invoice numbers across scans), composite QA score (`0–100`), and manual-review flagging.
- **Cloud MySQL Persistence (TiDB Cloud Serverless)**: Normalized 4-table schema (`processing_batches`, `documents`, `extracted_data`, `validation_errors`) using TLS/SSL (`certifi`) and parameterized `%s` queries, with graceful offline fallback.
- **Automated Excel Reporting**:
  - **Batch report**: 4 styled sheets (*Extracted Data*, *Validation Errors*, *Duplicate Records*, *Processing Summary* with KPIs & embedded `BarChart`).
  - **History export**: One-click `Export History (Excel)` (`docuflow_history.xlsx`) directly from TiDB Cloud / MySQL.
- **Modern Mobile-Friendly React Dashboard**: 2-column upload workspace, live health pills (*Tesseract OCR*, *OpenAI API*, *MySQL*), always-visible KPI strip, 2×2 mobile tab grid, searchable/filterable tables, full detail slide-over drawer, **View File** inline preview, per-row **Delete**, and **Clear All** history.

---

## Project Structure

```text
docuflow-ai/
├── config.py                     # AppConfig & privacy-safe logging
├── document_loader.py            # DocumentLoader (validation, SHA-256, safe storage)
├── pdf_extractor.py              # DocumentExtractor (PDF / DOCX / TXT / Image)
├── ocr_processor.py              # OCRProcessor (Tesseract OCR & optional OCRmyPDF)
├── openai_extractor.py           # OpenAIClientBase & OpenAIExtractor
├── document_classifier.py        # DocumentClassifier (inherits OpenAIClientBase)
├── data_validator.py             # DataValidator (data-driven QA & duplicate detection)
├── database.py                   # MySQLRepository (TiDB Cloud TLS, CRUD, history)
├── excel_report.py               # ExcelReportBuilder (4-sheet OpenPyXL workbook)
├── pipeline.py                   # DocumentPipeline façade + regex fallback
├── app.py                        # DocumentAPI (Starlette ASGI + SPA hosting)
├── schema.sql                    # Standalone MySQL / TiDB schema & sample queries
├── Dockerfile                    # Single-container build (Node + Python + Tesseract)
├── frontend/                     # React 18 + Vite responsive dashboard
│   ├── src/App.jsx
│   ├── src/api.js
│   ├── src/components/DocumentDetailModal.jsx
│   └── src/index.css
├── scripts/generate_samples.py   # Sample PDF/DOCX/TXT/PNG generator
├── samples/                      # 7 bundled non-confidential sample documents
├── tests/                        # 37 automated unit & integration tests
├── requirements.txt
└── .env.example
```

---

## OOP Design Highlights

- **Inheritance**: `OpenAIExtractor` and `DocumentClassifier` inherit client setup, exponential-backoff retries, and JSON parsing from `OpenAIClientBase`.
- **Composition**: `DocumentExtractor` composes `OCRProcessor` for scanned PDF pages and images.
- **Façade**: `DocumentPipeline` connects all 6 modules behind a single `pipeline.run(sources)` call.
- **Repository Pattern**: `MySQLRepository` isolates all parameterized SQL queries and TLS/SSL logic inside one class.

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Status of Tesseract OCR, AI config, MySQL/TiDB, and limits |
| `GET` | `/api/samples` | Lists bundled sample documents in `samples/` |
| `POST` | `/api/process` | Uploads & processes a batch of documents (`multipart/form-data`) |
| `POST` | `/api/process-samples` | One-click demo run over all files in `samples/` |
| `GET` | `/api/reports/{batch_id}/excel` | Downloads the 4-sheet `.xlsx` batch report |
| `GET` | `/api/history` | Fetches recent documents from TiDB Cloud / MySQL |
| `DELETE` | `/api/history` | Clears all stored records & uploaded previews |
| `GET` | `/api/history/excel` | Exports full history as `docuflow_history.xlsx` |
| `GET` | `/api/documents/{document_id}` | Returns full extracted JSON & QA issues for a document |
| `DELETE` | `/api/documents/{document_id}` | Deletes a single document from DB & disk |
| `GET` | `/api/documents/{document_id}/file` | Streams the original file inline for browser preview |

---

## Local Setup

```powershell
# 1. Backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env

# 2. Frontend build (optional for dev hot-reload: `npm run dev`)
cd frontend
npm install
npm run build
cd ..

# 3. Run single-server app
python -m uvicorn app:app --reload --port 8000
```

Open **`http://localhost:8000`**.

### Run Tests

```powershell
python -m unittest discover -s tests -v
```

---

## Deployment (Render + TiDB Cloud)

This repo includes a multi-stage [`Dockerfile`](Dockerfile) that builds the React frontend, installs **Tesseract OCR**, and serves everything on one port via Uvicorn.

Set these environment variables in **Render → Environment**:
- `MYSQL_HOST`, `MYSQL_PORT` (`4000`), `MYSQL_DATABASE` (`test`), `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_SSL` (`true`)
- `OPENAI_API_KEY` *(your OpenRouter or OpenAI key)*
- `OPENAI_BASE_URL` (`https://openrouter.ai/api/v1`)
- `OPENAI_MODEL` (`openrouter/free`)
- `TESSERACT_CMD` (`tesseract`)

---

## Security & Privacy Practices

- All credentials live in `.env` / Render Environment Variables — never hardcoded or committed.
- Logs record metadata only (`document_id`, format, counts, tokens, error codes) — never raw document text or PII.
- Magic-byte and ZIP CRC checks validate file integrity before OCR or AI calls.
- Parameterized `%s` SQL queries prevent SQL injection; filenames and IDs are sanitized against path traversal.
