# ---- stage 1: build the React bundle -------------------------------------
FROM node:22-slim AS frontend

WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build


# ---- stage 2: runtime ------------------------------------------------------
FROM python:3.11-slim AS runtime

# fonts-dejavu-core gives the PDF generator a Unicode face, without which
# reports fall back to Helvetica and lose the ₹ symbol.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core curl tini \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PROPERTYAUDIT_DATA_DIR=/data \
    PROPERTYAUDIT_BIND_HOST=0.0.0.0

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/ ./backend/
COPY --from=frontend /build/dist ./frontend/dist

# Runs unprivileged; /data is the only writable path it needs.
RUN useradd --create-home --uid 10001 audit \
    && mkdir -p /data \
    && chown -R audit:audit /data /app
USER audit

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz || exit 1

WORKDIR /app/backend
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
