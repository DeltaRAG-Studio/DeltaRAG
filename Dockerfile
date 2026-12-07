FROM node:24-bookworm-slim AS frontend
WORKDIR /studio
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN corepack enable && pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM python:3.12-slim AS application
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
ARG UV_DEFAULT_INDEX
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --extra postgres --extra redis --no-emit-project \
    -o /tmp/requirements.txt && \
    uv pip install --system --require-hashes -r /tmp/requirements.txt && rm /tmp/requirements.txt
COPY README.md ./
COPY src/ ./src/
RUN uv pip install --system --no-deps .
COPY --from=frontend /studio/dist ./frontend/dist
EXPOSE 8000
CMD ["deltarag-api"]

FROM application AS docling
ARG UV_DEFAULT_INDEX
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --extra postgres --extra redis --extra docling-container \
    --no-emit-project --format pylock.toml -o /tmp/pylock.docling.toml && \
    uv pip install --system --no-deps --require-hashes -r /tmp/pylock.docling.toml && \
    rm /tmp/pylock.docling.toml
ENV HF_HOME=/app/data/.cache/huggingface
RUN python -c 'from docling.document_converter import DocumentConverter'

FROM application AS runtime
