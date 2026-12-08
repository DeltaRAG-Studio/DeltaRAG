#!/bin/sh
# Start an isolated Full backing stack and run the v0.3.0 production smoke.
# The API itself runs from this checkout, so the smoke covers the GA code
# rather than a previously published image. No vision key is required.
set -eu
cd "$(dirname "$0")/.."
project=deltarag-v030-smoke

if ! docker ps --format '{{.Names}}' | grep -qx deltarag-v030-docling; then
  docker rm -f deltarag-v030-docling >/dev/null 2>&1 || true
  docker run -d --name deltarag-v030-docling --restart no \
    -p 127.0.0.1:15001:5001 \
    ghcr.io/docling-project/docling-serve:v1.41.0 >/dev/null
fi

COMPOSE_PROJECT_NAME=$project \
  POSTGRES_PORT=55432 \
  QDRANT_PORT=26333 \
  QDRANT_GRPC_PORT=26334 \
  REDIS_PORT=26379 \
  RUSTFS_PORT=29000 \
  RUSTFS_CONSOLE_PORT=29001 \
  docker compose -f docker-compose.yml --profile enterprise \
  up -d --no-deps --wait --wait-timeout 180 paradedb qdrant rustfs redis

export DELTARAG_TEST_POSTGRES_DSN='postgresql://deltarag:deltarag@127.0.0.1:55432/deltarag'
export DELTARAG_TEST_QDRANT_URL='http://127.0.0.1:26333'
export DELTARAG_TEST_REDIS_URL='redis://127.0.0.1:26379/0'
export DELTARAG_TEST_S3_ENDPOINT='http://127.0.0.1:29000'
export DELTARAG_DOCLING_SERVE_URL='http://127.0.0.1:15001'
i=0
until curl -sf "$DELTARAG_DOCLING_SERVE_URL/health" >/dev/null; do
  i=$((i + 1))
  if [ "$i" -gt 60 ]; then
    echo "Docling Serve did not become healthy" >&2
    docker logs deltarag-v030-docling | tail -30 >&2
    exit 1
  fi
  sleep 2
done
.venv/bin/python scripts/v030_ga_smoke.py
