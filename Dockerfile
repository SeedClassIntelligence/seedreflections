# Stage 1: Build the TypeScript/React Dark Console (/app) and embedded AI Playground (/assets/agent-workspace.*)
FROM node:22-alpine AS web-builder

WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build


# Stage 2: Production Python 3.14 unified runtime (FastAPI + legacy bridge + CLI-Anything CLI)
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SEED_REFLECTIONS_HOST=0.0.0.0 \
    SEED_REFLECTIONS_PORT=8476 \
    SEED_REFLECTIONS_DATA_DIR=/data \
    SEED_REFLECTIONS_UPLOAD_JOBS_DIR=/data/uploads/jobs \
    SEED_REFLECTIONS_MIGRATE_LEGACY=0

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

ENV SEED_SEMANTIC_MODEL_DIR=/opt/seed-model OPENBLAS_NUM_THREADS=1
COPY scia_api/semantic_model.py /opt/semantic_model.py
RUN python /opt/semantic_model.py

COPY cli/ ./cli/
COPY packages/srt1/ ./packages/srt1/
RUN pip install --no-cache-dir ./cli ./packages/srt1 \
    && addgroup --system seed \
    && adduser --system --ingroup seed seed \
    && mkdir -p /data/uploads/jobs /data/blobs \
    && chown -R seed:seed /data

COPY --chown=seed:seed . .
COPY --from=web-builder --chown=seed:seed /web/dist /app/web/dist
COPY --from=web-builder --chown=seed:seed /web/dist-embed /app/web/dist-embed

USER seed
EXPOSE 8476
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8476/api/v2/health',timeout=3)); assert d['status']=='healthy' and d.get('runtime')=='fastapi_unified'"

CMD ["python", "-m", "scia_api"]
