# ==========================================================
# DocuFlow AI — Single-Container Production Dockerfile
# Builds React frontend + runs Python API + Tesseract OCR
# ==========================================================

# Stage 1: Build React + Vite frontend
FROM node:20-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python + Tesseract OCR runtime
FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TESSERACT_CMD=tesseract

# Install Tesseract OCR system binary
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend code & sample files
COPY *.py schema.sql ./
COPY samples/ ./samples/
COPY scripts/ ./scripts/

# Copy compiled React frontend from Stage 1
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Ensure runtime directories exist
RUN mkdir -p uploads outputs logs

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
