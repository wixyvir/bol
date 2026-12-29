# syntax=docker/dockerfile:1

# ---- client build -----------------------------------------------------------
FROM node:22-slim AS client
WORKDIR /src/client
COPY client/package.json client/package-lock.json ./
RUN npm ci
COPY client/ ./
RUN npm run build

# ---- server -----------------------------------------------------------------
FROM python:3.12-slim AS server
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app/server
# Dependencies first, so code changes do not invalidate this layer.
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY server/ ./
RUN uv sync --frozen --no-dev

COPY assets/ /app/assets/
COPY --from=client /src/client/dist /app/client/dist

RUN useradd --system --uid 10001 bol
# The only place the server may write to: the optional call log (LLM_LOG_PATH=/data/...).
RUN install -d -o bol -m 700 /data
USER bol

ENV PATH="/app/server/.venv/bin:$PATH" \
    BOL_HOST=0.0.0.0 \
    BOL_PORT=8000 \
    BOL_ASSETS_DIR=/app/assets \
    BOL_CLIENT_DIST_DIR=/app/client/dist
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["bol-server"]
