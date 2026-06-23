# --- Stage 1: build React SPA ---
FROM node:22-alpine AS web-build

WORKDIR /app/web

COPY web/package.json web/package-lock.json* ./
RUN npm ci

COPY web/ ./
RUN npm run build

# --- Stage 2: Python runtime ---
FROM python:3.13-slim-bookworm AS runtime

ARG INSTALL_OCR=true

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && if [ "$INSTALL_OCR" = "true" ]; then \
        apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1; \
    fi \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN if [ "$INSTALL_OCR" = "true" ]; then \
        export PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0 FLAGS_use_mkldnn=0 && \
        uv sync --frozen --no-dev --extra ocr; \
    else \
        uv sync --frozen --no-dev; \
    fi

COPY docker/ocr-warmup.py ./docker/ocr-warmup.py
RUN if [ "$INSTALL_OCR" = "true" ]; then \
        export PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0 FLAGS_use_mkldnn=0 && \
        python docker/ocr-warmup.py \
        || echo "[ocr-warmup] skipped during build; models will download on first OCR request"; \
    fi

ENV PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0 \
    FLAGS_use_mkldnn=0

COPY src/ ./src/
COPY config/ ./config/
COPY alembic/ ./alembic/
COPY alembic.ini ./

COPY --from=web-build /app/web/dist ./web/dist

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/entrypoint.sh"]
