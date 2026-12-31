# Build from the clean directory produced by deploy/prepare_space.py.
FROM node:22-alpine AS ui
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN VITE_API_BASE_URL="" VITE_SPACE_DEMO=true npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/home/user \
    APP_ENV=production SPACE_DEMO=true LLM_PROVIDER=groq VIETQR_MOCK_MODE=true \
    FASTEMBED_CACHE_PATH=/home/user/.cache/fastembed ANONYMIZED_TELEMETRY=False \
    OMP_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false PORT=7860 TZ=Asia/Ho_Chi_Minh
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 tzdata \
    && rm -rf /var/lib/apt/lists/* && useradd -m -u 1000 user
COPY requirements.railway.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
USER user
WORKDIR /home/user/app
COPY --chown=user:user backend/ ./backend/
COPY --chown=user:user data/catalog.json data/care_guides.json ./data/
COPY --chown=user:user deploy/build_catalog.py ./deploy/
RUN python -m deploy.build_catalog
ENV HF_HUB_OFFLINE=1
COPY --from=ui --chown=user:user /frontend/dist ./frontend/dist
EXPOSE 7860
CMD ["sh", "-c", "exec uvicorn backend.api.main:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1 --no-access-log"]
