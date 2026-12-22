"""
scripts/generate_samples.py
---------------------------
Generate realistic, non-confidential sample documents inside `samples/`
covering every supported format and QA scenario, then run the pipeline once
to produce `outputs/sample_document_report.xlsx`.

Run with:
    python scripts/generate_samples.py
"""

from __future__ import annotations

import io
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import docx
import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont

from config import CONFIG
from pipeline import process_documents_batch


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("arial.ttf", "DejaVuSans.ttf", "calibri.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _create_digital_pdf(path: Path, title: str, lines: list[str]) -> None:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((60, 72), title, fontsize=18)
    y = 115
    for line in lines:
        page.insert_text((60, y), line, fontsize=11)
        y += 22
    doc.save(path)
    doc.close()


def _render_lines_png(title: str, lines: list[str]) -> bytes:
    img = Image.new("RGB", (1500, 900), color=(252, 252, 250))
    draw = ImageDraw.Draw(img)
    title_font = _load_font(44)
    body_font = _load_font(28)

    # Subtle border simulating a clean scanned sheet
    draw.rectangle([28, 28, 1472, 872], outline=(210, 215, 225), width=3)
    draw.text((70, 65), title, fill=(20, 30, 50), font=title_font)
    draw.line([(70, 130), (1430, 130)], fill=(180, 190, 205), width=2)

    y = 165
    for line in lines:
        draw.text((70, y), line, fill=(30, 35, 45), font=body_font)
        y += 56

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_docx_resume(path: Path) -> None:
    document = docx.Document()
    document.add_heading("Resume - Alex Rivera", level=1)
    document.add_paragraph("Candidate: Alex Rivera")
    document.add_paragraph("Senior Python Developer & Data Automation Engineer")
    document.add_paragraph("Email: alex.rivera@example.org")
    document.add_paragraph("Phone: +1 (415) 555-0148")
    document.add_paragraph("Date: 2026-12-10")

    document.add_heading("Work Experience", level=2)
    table = document.add_table(rows=3, cols=3)
    headers = ["Company", "Role", "Years"]
    for i, h in enumerate(headers):
        table.cell(0, i).text = h
    rows = [
        ("Northstar Labs", "Python Automation Engineer", "2023 - 2026"),
        ("Insight Data Co", "Junior Data Analyst", "2021 - 2023"),
    ]
    for r_idx, row in enumerate(rows, start=1):
        for c_idx, val in enumerate(row):
            table.cell(r_idx, c_idx).text = val

    document.add_heading("Education", level=2)
    document.add_paragraph("B.Tech in Computer Science, 2021")
    document.add_heading("Technical Skills", level=2)
    document.add_paragraph("Python, SQL, MySQL, Pandas, OpenPyXL, OCR, FastAPI, React")
    document.add_heading("Certifications", level=2)
    document.add_paragraph("Microsoft Certified: Data Fundamentals")
    document.save(path)


def generate_all_samples() -> list[Path]:
    CONFIG.ensure_directories()
    samples_dir = CONFIG.sample_dir

    # 1. Digital PDF Invoice
    inv_path = samples_dir / "sample_invoice_acme.pdf"
    _create_digital_pdf(
        inv_path,
        "TAX INVOICE",
        [
            "Invoice Number: INV-2026-1001",
            "Reference: REF-88201",
            "From: Acme Cloud Services Pvt Ltd",
            "Bill To: Iota Analytics",
            "Date: 2026-12-18",
            "Due Date: 2027-01-17",
            "Email: billing@acmecloud.example",
            "Phone: +91 98765 43210",
            "Subtotal: USD 2,400.00",
            "Amount Due: USD 2,400.00",
            "Payment Terms: Net 30 days",
        ],
    )

    # 2. Exact binary duplicate PDF (tests SHA-256 duplicate file detection)
    dup_path = samples_dir / "sample_invoice_acme_copy.pdf"
    shutil.copyfile(inv_path, dup_path)

    # 3. Scanned PNG Invoice Image (tests live Tesseract OCR)
    scanned_png = samples_dir / "sample_scanned_invoice.png"
    png_bytes = _render_lines_png(
        "INVOICE INV-2026-2045",
        [
            "Vendor: BluePeak Office Supplies",
            "Bill To: Iota Analytics",
            "Reference: PO-44109",
            "Date: 2026-12-15",
            "Email: accounts@bluepeak.example",
            "Phone: +1 212 555 0199",
            "Subtotal: USD 780.00",
            "Amount Due: USD 780.00",
        ],
    )
    scanned_png.write_bytes(png_bytes)

    # 4. Scanned PDF Contract (image-only PDF -> triggers automatic OCR)
    scanned_pdf = samples_dir / "sample_scanned_contract.pdf"
    contract_png = _render_lines_png(
        "SERVICE AGREEMENT",
        [
            "Reference: CNT-2026-009",
            "Party A: Horizon Data Systems",
            "Party B: Iota Analytics",
            "Effective Date: 2026-12-01",
            "Email: legal@horizondata.example",
            "Phone: +44 20 7946 0958",
            "Terms and Conditions: Both parties agree to confidentiality.",
            "Indemnification applies as stated in Section 8.",
        ],
    )
    pdf = fitz.open()
    page = pdf.new_page(width=750, height=450)
    page.insert_image(page.rect, stream=contract_png)
    pdf.save(scanned_pdf)
    pdf.close()

    # 5. DOCX Resume (paragraphs + table)
    resume_path = samples_dir / "sample_resume_alex.docx"
    _create_docx_resume(resume_path)

    # 6. TXT Legal Notice with intentionally malformed email & short phone (QA test!)
    notice_path = samples_dir / "sample_legal_notice.txt"
    notice_path.write_text(
        "\n".join(
            [
                "LEGAL NOTICE - DEMAND LETTER",
                "Reference: LEG-2026-312",
                "From: Sterling Legal Associates",
                "To: Example Holdings Inc",
                "Date: 2026-12-19",
                "Email: invalid-email@@example",
                "Phone: +1 312 555 0172",
                "You are hereby notified pursuant to the agreement terms to cease and desist",
                "unauthorized distribution within 14 days. Contact attorney office promptly.",
            ]
        ),
        encoding="utf-8",
    )

    # 7. Digital PDF Quarterly Report
    report_path = samples_dir / "sample_quarterly_report.pdf"
    _create_digital_pdf(
        report_path,
        "QUARTERLY OPERATIONS REPORT - Q4 2026",
        [
            "Reference: RPT-2026-Q4",
            "Prepared for: Executive Leadership Team",
            "Client: Iota Analytics",
            "Date: 2026-12-20",
            "Email: analytics@iota.example",
            "Executive Summary: Automated document ingestion reduced manual",
            "processing time by 68 percent across invoices, contracts, and notices.",
            "Findings: OCR accuracy averaged above 91 percent on clean scans.",
            "Methodology: Evaluated 120 multi-format files with QA validation rules.",
            "Conclusion: Ready for phased production rollout in Q1 2027.",
        ],
    )

    return [
        inv_path,
        dup_path,
        scanned_png,
        scanned_pdf,
        resume_path,
        notice_path,
        report_path,
    ]


def main() -> None:
    sample_files = generate_all_samples()
    print(f"Generated {len(sample_files)} sample documents in {CONFIG.sample_dir}")

    result = process_documents_batch(
        sample_files,
        enable_ocr=True,
        use_offline_fallback=True,
        persist_to_db=False,
        output_excel_path=CONFIG.output_dir / "sample_document_report.xlsx",
    )
    print("Sample batch KPIs:", result.kpis())
    print("Sample Excel report saved to:", result.report_path)


if __name__ == "__main__":
    main()
