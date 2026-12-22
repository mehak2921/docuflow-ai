"""excel_report.py — Module 6B: Styled 4-sheet OpenPyXL report builder (OOP)."""

from __future__ import annotations

import io
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from config import get_logger
from data_validator import DuplicateRecordInfo, ProcessedDocumentRecord, ValidationIssue
from document_loader import RejectedDocument

logger = get_logger(__name__)

_HEADER_FILL = PatternFill("solid", fgColor="1E293B")
_SUB_FILL = PatternFill("solid", fgColor="E2E8F0")
_ZEBRA_FILL = PatternFill("solid", fgColor="F8FAFC")
_TITLE_FILL = PatternFill("solid", fgColor="0F172A")
_STATUS_FILLS = {
    "Valid": PatternFill("solid", fgColor="DCFCE7"), "success": PatternFill("solid", fgColor="DCFCE7"),
    "Unique": PatternFill("solid", fgColor="DCFCE7"), "Needs Review": PatternFill("solid", fgColor="FEF3C7"),
    "WARNING": PatternFill("solid", fgColor="FEF3C7"), "Duplicate File": PatternFill("solid", fgColor="DBEAFE"),
    "Duplicate Record": PatternFill("solid", fgColor="E0E7FF"), "Invalid": PatternFill("solid", fgColor="FEE2E2"),
    "Failed": PatternFill("solid", fgColor="FEE2E2"), "failed": PatternFill("solid", fgColor="FEE2E2"),
    "ERROR": PatternFill("solid", fgColor="FEE2E2"),
}
_BORDER = Border(*(Side(style="thin", color="CBD5E1"),) * 4)
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=10, name="Calibri")
_BODY_FONT = Font(color="0F172A", size=10, name="Calibri")
_ORDERED_CATS = ["Invoices", "Resumes", "Contracts", "Legal notices", "Reports", "Other documents"]


class ExcelReportBuilder:
    """Builds a formatted 4-sheet Excel report with KPIs and an embedded category chart."""

    def __init__(
        self, records: list[ProcessedDocumentRecord], issues: list[ValidationIssue],
        duplicates: list[DuplicateRecordInfo], rejected: list[RejectedDocument] | None = None,
        batch_id: str | None = None,
    ) -> None:
        self.records = records
        self.issues = issues
        self.duplicates = duplicates
        self.rejected = rejected or []
        self.batch_id = batch_id

    @staticmethod
    def _write_table(
        ws: Any, headers: list[str], rows: list[list[Any]], *,
        status_cols: set[int] | None = None, wrap_cols: set[int] | None = None,
    ) -> None:
        ws.append(headers)
        for col in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=col)
            c.fill, c.font, c.border = _HEADER_FILL, _HEADER_FONT, _BORDER
            c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 24

        status_c, wrap_c = status_cols or set(), wrap_cols or set()
        for r_idx, row in enumerate(rows, start=2):
            ws.append(row)
            for c_idx in range(1, len(headers) + 1):
                c = ws.cell(row=r_idx, column=c_idx)
                c.font, c.border = _BODY_FONT, _BORDER
                c.alignment = Alignment(vertical="top", horizontal="left", wrap_text=c_idx in wrap_c)
                if c_idx in status_c and str(c.value) in _STATUS_FILLS:
                    c.fill = _STATUS_FILLS[str(c.value)]
                elif r_idx % 2 == 1:
                    c.fill = _ZEBRA_FILL

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, ws.max_row)}"
        for col in range(1, len(headers) + 1):
            width = max((len(str(ws.cell(r, col).value or "").splitlines()[0]) if ws.cell(r, col).value else 0 for r in range(1, ws.max_row + 1)), default=10)
            ws.column_dimensions[get_column_letter(col)].width = max(12, min(width + 3, 44))

    def _build_extracted_sheet(self, ws: Any) -> None:
        ws.title = "Extracted Data"
        headers = [
            "Document ID", "Filename", "Format", "Extraction Method", "Category", "Document Type",
            "Extracted Names", "Email Addresses", "Phone Numbers", "Important Dates",
            "Reference Numbers", "Invoice Number", "OCR Confidence (%)", "Confidence Score",
            "Extraction Status", "Validation Status", "Duplicate Status", "Needs Manual Review", "Summary",
        ]
        rows = [
            [
                r.document_id, r.filename, r.doc_format.upper(), r.extraction_method, r.category,
                r.document_type or "", "; ".join(r.names), "; ".join(r.emails), "; ".join(r.phone_numbers),
                "; ".join(r.important_dates), "; ".join(r.reference_numbers), r.invoice_number or "",
                r.ocr_confidence if r.ocr_confidence is not None else "N/A", r.confidence_score,
                r.extraction_status, r.validation_status, r.duplicate_status,
                "Yes" if r.needs_manual_review else "No", r.summary or "",
            ]
            for r in self.records
        ]
        self._write_table(ws, headers, rows, status_cols={15, 16, 17}, wrap_cols={7, 8, 9, 10, 11, 19})

    def _build_errors_sheet(self, ws: Any) -> None:
        ws.title = "Validation Errors"
        rows = [
            ["REJECTED", rej.original_filename, "ERROR", rej.error_code, "upload_validation", rej.error_message, "Replace with valid file."]
            for rej in self.rejected
        ] + [
            [i.document_id, i.filename, i.severity, i.error_code, i.field_name, i.message, i.review_action]
            for i in self.issues
        ]
        if not rows:
            rows = [["—", "No validation errors or warnings.", "Valid", "—", "—", "—", "—"]]
        self._write_table(ws, ["Document ID", "Filename", "Severity", "Error Code", "Field", "Message", "Review Action"], rows, status_cols={3}, wrap_cols={6, 7})

    def _build_duplicates_sheet(self, ws: Any) -> None:
        ws.title = "Duplicate Records"
        rows = [[d.document_id, d.filename, d.duplicate_type, d.duplicate_of_id, d.match_basis, d.sha256_prefix] for d in self.duplicates]
        if not rows:
            rows = [["—", "No duplicates detected.", "Unique", "—", "—", "—"]]
        self._write_table(ws, ["Document ID", "Filename", "Duplicate Type", "Duplicate Of ID", "Match Basis", "SHA-256 Prefix"], rows, status_cols={3}, wrap_cols={5})

    def _build_summary_sheet(self, ws: Any) -> None:
        ws.title = "Processing Summary"
        ws.merge_cells("A1:E1")
        ws["A1"].value = "AI Document Processing & Automation — Summary Report"
        ws["A1"].font, ws["A1"].fill = Font(color="FFFFFF", bold=True, size=14), _TITLE_FILL
        ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[1].height = 30
        ws.merge_cells("A2:E2")
        ws["A2"].value = f"Batch: {self.batch_id or 'N/A'}  |  Generated: {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}"
        ws["A2"].fill, ws["A2"].font = _SUB_FILL, Font(color="475569", italic=True, size=9)

        kpis = [
            ("Total Submitted", len(self.records) + len(self.rejected)),
            ("Accepted & Processed", len(self.records)),
            ("Rejected on Upload", len(self.rejected)),
            ("Successful Extractions", sum(1 for r in self.records if r.extraction_status == "success")),
            ("Failed / Rejected", sum(1 for r in self.records if r.extraction_status == "failed") + len(self.rejected)),
            ("OCR-Processed Documents", sum(1 for r in self.records if r.ocr_used)),
            ("Valid (No QA Issues)", sum(1 for r in self.records if r.validation_status == "Valid")),
            ("Needs Manual Review", sum(1 for r in self.records if r.needs_manual_review)),
            ("Duplicates Detected", len(self.duplicates)),
            ("Validation Issues Logged", len(self.issues)),
            ("Avg Confidence Score", round(sum(r.confidence_score for r in self.records) / len(self.records), 1) if self.records else 0.0),
            ("OpenAI Tokens Used", sum(r.total_tokens for r in self.records)),
        ]
        self._mini_block(ws, 4, 1, "Key Metrics", ["Metric", "Value"], kpis)

        cat_counts = Counter(r.category for r in self.records)
        self._mini_block(ws, 4, 4, "Documents by Category", ["Category", "Count"], [(c, cat_counts.get(c, 0)) for c in _ORDERED_CATS])

        method_counts = Counter(r.extraction_method for r in self.records)
        self._mini_block(ws, 20, 1, "Extraction Methods", ["Method", "Count"], sorted(method_counts.items()))

        chart = BarChart()
        chart.type, chart.style, chart.title, chart.legend = "col", 10, "Documents by Category", None
        chart.y_axis.title, chart.y_axis.majorUnit = "Count", 1
        chart.add_data(Reference(ws, min_col=5, min_row=5, max_row=5 + len(_ORDERED_CATS)), titles_from_data=True)
        chart.set_categories(Reference(ws, min_col=4, min_row=6, max_row=5 + len(_ORDERED_CATS)))
        chart.series[0].graphicalProperties.solidFill = "2563EB"
        chart.width, chart.height = 16, 9
        ws.add_chart(chart, "D13")

        for col, width in (("A", 32), ("B", 14), ("C", 4), ("D", 22), ("E", 12)):
            ws.column_dimensions[col].width = width

    @staticmethod
    def _mini_block(ws: Any, row: int, col: int, title: str, headers: list[str], rows: list[tuple[Any, Any]]) -> None:
        ws.cell(row=row, column=col, value=title).font = Font(color="0F172A", bold=True, size=11)
        for offset, h in enumerate(headers):
            c = ws.cell(row=row + 1, column=col + offset, value=h)
            c.fill, c.font, c.border = _HEADER_FILL, _HEADER_FONT, _BORDER
        for idx, (k, v) in enumerate(rows, start=row + 2):
            c1, c2 = ws.cell(row=idx, column=col, value=k), ws.cell(row=idx, column=col + 1, value=v)
            c1.border, c2.border = _BORDER, _BORDER
            c1.font, c2.font = _BODY_FONT, Font(color="0F172A", bold=True, size=10)
            c2.alignment = Alignment(horizontal="right")

    def build(self) -> Workbook:
        wb = Workbook()
        self._build_extracted_sheet(wb.active)
        self._build_errors_sheet(wb.create_sheet())
        self._build_duplicates_sheet(wb.create_sheet())
        self._build_summary_sheet(wb.create_sheet())
        return wb

    def save(self, output_path: str | Path) -> Path:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.build().save(dest)
        logger.info("Excel report generated batch_id=%s rows=%d", self.batch_id or "n/a", len(self.records))
        return dest.resolve()

    def to_bytes(self) -> bytes:
        buf = io.BytesIO()
        self.build().save(buf)
        return buf.getvalue()


# Convenience aliases
def build_workbook(records, issues, duplicates, rejected=None, *, batch_id=None) -> Workbook:
    return ExcelReportBuilder(records, issues, duplicates, rejected, batch_id).build()


def generate_excel_report(records, issues, duplicates, output_path, rejected=None, *, batch_id=None) -> Path:
    return ExcelReportBuilder(records, issues, duplicates, rejected, batch_id).save(output_path)


def generate_excel_bytes(records, issues, duplicates, rejected=None, *, batch_id=None) -> bytes:
    return ExcelReportBuilder(records, issues, duplicates, rejected, batch_id).to_bytes()
