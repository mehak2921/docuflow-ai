"""app.py — Starlette ASGI backend serving the React dashboard & REST API."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from config import CONFIG, get_logger
from database import MySQLRepository
from document_loader import SUPPORTED_EXTENSIONS
from ocr_processor import get_ocr_capabilities
from pipeline import DocumentPipeline, PipelineBatchResult, has_valid_openai_key

logger = get_logger(__name__)
FRONTEND_DIST = CONFIG.base_dir / "frontend" / "dist"


class _UploadedBuffer:
    def __init__(self, name: str, data: bytes) -> None:
        self.name, self._data = name, data

    def getvalue(self) -> bytes:
        return self._data


class DocumentAPI:
    """Encapsulates route handlers, pipeline instance, and session history."""

    def __init__(self) -> None:
        self.repo = MySQLRepository()
        self.pipeline = DocumentPipeline(repo=self.repo)
        self.report_paths: dict[str, Path] = {}
        self.history: deque[dict[str, Any]] = deque(maxlen=100)

    @staticmethod
    def _bool_param(val: Any, default: bool = True) -> bool:
        return default if val is None else str(val).strip().lower() in ("1", "true", "yes", "on")

    def _remember(self, result: PipelineBatchResult) -> None:
        if result.report_path:
            self.report_paths[result.batch_id] = Path(result.report_path)
        source = "mysql" if result.db_result.get("saved") else "session"
        for r in result.records:
            self.history.appendleft({
                "document_id": r.document_id, "batch_id": result.batch_id, "filename": r.filename,
                "doc_format": r.doc_format, "category": r.category, "extraction_method": r.extraction_method,
                "extraction_status": r.extraction_status, "validation_status": r.validation_status,
                "duplicate_status": r.duplicate_status, "confidence_score": r.confidence_score,
                "needs_manual_review": r.needs_manual_review, "processed_at": r.processed_at, "source": source,
            })

    async def health(self, _req: Request) -> JSONResponse:
        return JSONResponse({
            "status": "ok",
            "ocr": get_ocr_capabilities(),
            "openai": {"configured": has_valid_openai_key(), "model": CONFIG.openai_model, "max_input_chars": CONFIG.openai_max_input_chars},
            "database": self.repo.health_check().to_dict(),
            "limits": {"supported_extensions": list(SUPPORTED_EXTENSIONS), "max_file_size_mb": CONFIG.max_file_size_mb, "max_batch_files": CONFIG.max_batch_files},
        })

    async def samples(self, _req: Request) -> JSONResponse:
        CONFIG.ensure_directories()
        items = [{"filename": p.name, "extension": p.suffix.lower(), "size_bytes": p.stat().st_size}
                 for p in sorted(CONFIG.sample_dir.iterdir()) if p.is_file() and p.name != ".gitkeep"]
        return JSONResponse({"samples": items, "count": len(items)})

    async def process(self, req: Request) -> JSONResponse:
        form = await req.form()
        buffers = [
            _UploadedBuffer(item.filename or "unnamed_file", await item.read())
            for item in form.getlist("files") if hasattr(item, "read") and hasattr(item, "filename")
        ]
        if not buffers:
            return JSONResponse({"detail": "Upload at least one document."}, status_code=400)
        try:
            result = self.pipeline.run(
                buffers,
                enable_ocr=self._bool_param(form.get("enable_ocr")),
                use_offline_fallback=self._bool_param(form.get("use_offline_fallback")),
                persist_to_db=self._bool_param(form.get("persist_to_db")),
            )
        except Exception as exc:
            logger.exception("Unhandled error in /api/process")
            return JSONResponse({"detail": f"Batch failed: {type(exc).__name__}"}, status_code=500)
        self._remember(result)
        return JSONResponse(result.to_api_dict())

    async def process_samples(self, req: Request) -> JSONResponse:
        CONFIG.ensure_directories()
        files = sorted(p for p in CONFIG.sample_dir.iterdir() if p.is_file() and p.name != ".gitkeep")
        if not files:
            return JSONResponse({"detail": "No sample files found in `samples/`."}, status_code=404)
        q = req.query_params
        result = self.pipeline.run(
            files,
            enable_ocr=self._bool_param(q.get("enable_ocr")),
            use_offline_fallback=self._bool_param(q.get("use_offline_fallback")),
            persist_to_db=self._bool_param(q.get("persist_to_db")),
        )
        self._remember(result)
        return JSONResponse(result.to_api_dict())

    async def download_excel(self, req: Request):
        safe_id = Path(req.path_params["batch_id"]).name
        path = self.report_paths.get(safe_id) or CONFIG.output_dir / f"{safe_id}.xlsx"
        if not path.is_file():
            return JSONResponse({"detail": f"Report not found for '{safe_id}'."}, status_code=404)
        return FileResponse(
            str(path), filename=f"{safe_id}_report.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    async def get_history(self, req: Request) -> JSONResponse:
        try:
            limit = max(1, min(int(req.query_params.get("limit", "50")), 200))
        except ValueError:
            limit = 50
        db_rows = self.repo.list_recent_documents(limit=limit)
        return JSONResponse({"source": "mysql", "items": db_rows} if db_rows else {"source": "session", "items": list(self.history)[:limit]})

    async def export_history_excel(self, req: Request):
        import io
        from openpyxl import Workbook
        from starlette.responses import Response
        from excel_report import ExcelReportBuilder

        db_rows = self.repo.list_recent_documents(limit=500)
        items = db_rows if db_rows else list(self.history)
        wb = Workbook()
        ws = wb.active
        ws.title = "Processing History"
        headers = [
            "Document ID", "Filename", "Format", "Category", "Extraction Method",
            "Extraction Status", "Validation Status", "Duplicate Status",
            "Confidence Score", "Needs Manual Review", "Processed At (UTC)",
        ]
        rows = [
            [
                r.get("document_id", ""), r.get("filename", ""), str(r.get("doc_format", "")).upper(),
                r.get("category", ""), r.get("extraction_method", ""), r.get("extraction_status", ""),
                r.get("validation_status", ""), r.get("duplicate_status", ""),
                r.get("confidence_score", ""), "Yes" if r.get("needs_manual_review") else "No",
                r.get("processed_at", ""),
            ]
            for r in items
        ]
        ExcelReportBuilder._write_table(ws, headers, rows, status_cols={6, 7, 8})
        buf = io.BytesIO()
        wb.save(buf)
        return Response(
            content=buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="docuflow_history.xlsx"'},
        )

    async def get_document_details(self, req: Request) -> JSONResponse:
        doc_id = Path(req.path_params["document_id"]).name
        details = self.repo.get_document_details(doc_id)
        if details is None:
            return JSONResponse({"detail": f"Document '{doc_id}' not found."}, status_code=404)
        return JSONResponse(details)

    async def view_document_file(self, req: Request):
        doc_id = Path(req.path_params["document_id"]).name
        filename = Path(req.query_params.get("filename", "")).name

        matches = list(CONFIG.upload_dir.glob(f"{doc_id}.*"))
        target = matches[0] if matches else (CONFIG.sample_dir / filename if filename else None)
        if target is None or not target.is_file():
            return JSONResponse({"detail": "Original file preview not available."}, status_code=404)
        return FileResponse(str(target), content_disposition_type="inline")

    async def delete_document(self, req: Request) -> JSONResponse:
        doc_id = Path(req.path_params["document_id"]).name
        self.repo.delete_document(doc_id)
        self.history = deque((item for item in self.history if item.get("document_id") != doc_id), maxlen=100)
        for path in CONFIG.upload_dir.glob(f"{doc_id}.*"):
            try:
                path.unlink()
            except OSError:
                pass
        return JSONResponse({"deleted": True, "document_id": doc_id})

    async def clear_history(self, _req: Request) -> JSONResponse:
        self.repo.clear_all_documents()
        self.history.clear()
        self.report_paths.clear()
        for path in CONFIG.upload_dir.iterdir():
            if path.is_file() and path.name != ".gitkeep":
                try:
                    path.unlink()
                except OSError:
                    pass
        return JSONResponse({"cleared": True})

    @staticmethod
    async def serve_spa(req: Request):
        full_path = req.path_params.get("full_path", "")
        if full_path.startswith("api/"):
            return JSONResponse({"detail": "API endpoint not found."}, status_code=404)
        target = FRONTEND_DIST / full_path
        if full_path and target.is_file():
            return FileResponse(str(target))
        index = FRONTEND_DIST / "index.html"
        if index.is_file():
            return FileResponse(str(index))
        return JSONResponse({"message": "API running. Build React frontend in `frontend/`.", "health": "/api/health"})


api = DocumentAPI()
routes: list[Any] = [
    Route("/api/health", api.health, methods=["GET"]),
    Route("/api/samples", api.samples, methods=["GET"]),
    Route("/api/process", api.process, methods=["POST"]),
    Route("/api/process-samples", api.process_samples, methods=["POST"]),
    Route("/api/reports/{batch_id}/excel", api.download_excel, methods=["GET"]),
    Route("/api/history", api.get_history, methods=["GET"]),
    Route("/api/history", api.clear_history, methods=["DELETE"]),
    Route("/api/history/excel", api.export_history_excel, methods=["GET"]),
    Route("/api/documents/{document_id}", api.get_document_details, methods=["GET"]),
    Route("/api/documents/{document_id}", api.delete_document, methods=["DELETE"]),
    Route("/api/documents/{document_id}/file", api.view_document_file, methods=["GET"]),
]
if (FRONTEND_DIST / "assets").is_dir():
    routes.append(Mount("/assets", app=StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="frontend-assets"))
routes.append(Route("/{full_path:path}", api.serve_spa, methods=["GET"]))

app = Starlette(
    routes=routes,
    middleware=[Middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])],
)
