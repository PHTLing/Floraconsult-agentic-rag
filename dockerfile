# Stage 1: Build React Frontend
FROM node:20-alpine AS frontend-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./

ENV VITE_API_BASE_URL=""
RUN npm run build

# Stage 2: Python FastAPI Backend + Static Frontend
FROM python:3.11-slim
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    SEED_STORAGE_DIR=/app/seed_storage

COPY requirements.railway.txt ./
RUN pip install --no-cache-dir -r requirements.railway.txt

COPY backend/ ./backend/
COPY data/ ./data/
COPY data/storage/ ./seed_storage/
COPY --from=frontend-builder /frontend/dist ./frontend/dist

RUN mkdir -p /app/data/storage

EXPOSE 8000

CMD ["sh", "-c", "mkdir -p /app/data/storage && if [ $(wc -c < /app/data/storage/flora.db 2>/dev/null || echo 0) -lt 500000 ]; then rm -rf /app/data/storage/flora.db* /app/data/storage/chroma_db && cp -rf /app/seed_storage/flora.db /app/data/storage/ && cp -rf /app/seed_storage/chroma_db /app/data/storage/; fi && uvicorn backend.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
