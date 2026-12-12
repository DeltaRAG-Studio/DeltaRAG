#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
  cat <<'HELP'
Usage: ./scripts/dev.sh

Starts the DeltaRAG API and Studio with hot reload. Press Ctrl+C to stop both.
Requires uv, Node.js, pnpm and curl. Dependencies are installed from the lockfiles.

  DELTARAG_PORT           API port (default: 8000)
  DELTARAG_FRONTEND_PORT  Studio port (default: 5173)
  DELTARAG_DEMO_MODE      Enable the demo tab (default: true)
  DELTARAG_DEV_DATA_DIR   Development data directory (default: data/dev)
HELP
  exit 0
fi

if (( $# > 0 )); then
  printf 'Unknown argument: %s. Run ./scripts/dev.sh --help for usage.\n' "$1" >&2
  exit 2
fi

for command in uv node pnpm curl; do
  if ! command -v "$command" >/dev/null; then
    printf 'Missing required command: %s\n' "$command" >&2
    exit 1
  fi
done

cd "$(dirname "${BASH_SOURCE[0]}")/.."
project_dir="$PWD"
data_dir="${DELTARAG_DEV_DATA_DIR:-$project_dir/data/dev}"
studio_port="${DELTARAG_FRONTEND_PORT:-5173}"

export DELTARAG_HOST=127.0.0.1
export DELTARAG_PORT="${DELTARAG_PORT:-8000}"
export DELTARAG_COOKIE_SECURE=false
export DELTARAG_CONFIG="${DELTARAG_CONFIG:-$data_dir/deltarag.yaml}"
export DELTARAG_STORAGE_BACKEND=sqlite
export DELTARAG_SQLITE_PATH="$data_dir/production/deltarag.db"
export DELTARAG_CAS_DIR="$data_dir/production/blobs"
export DELTARAG_VECTOR_BACKEND=embedded
export DELTARAG_OBJECT_STORE=local
export DELTARAG_CACHE_BACKEND=memory
export DELTARAG_EMBED_PROVIDER="${DELTARAG_EMBED_PROVIDER:-mock}"
export DELTARAG_RERANK_PROVIDER="${DELTARAG_RERANK_PROVIDER:-mock}"
export DELTARAG_DEMO_MODE="${DELTARAG_DEMO_MODE:-true}"
export DELTARAG_DEMO_SANDBOX_DIR="$data_dir/sandbox"

uv sync --frozen --inexact --python 3.12 --extra dev
python_bin="$(uv run --frozen --no-sync --python 3.12 python -c 'import sys; print(sys.executable)')"
pnpm --dir frontend install --frozen-lockfile

"$python_bin" - "$DELTARAG_HOST" "$DELTARAG_PORT" "$studio_port" <<'PY'
import socket
import sys
from contextlib import ExitStack

host, api_port, studio_port = sys.argv[1:]
with ExitStack() as sockets:
    for service, value in (("API", api_port), ("Studio", studio_port)):
        try:
            port = int(value)
            if not 1 <= port <= 65535:
                raise ValueError("port must be between 1 and 65535")
            listener = sockets.enter_context(socket.socket())
            listener.bind((host, port))
        except (ValueError, OSError) as exc:
            sys.exit(f"Cannot bind {service} to {host}:{value}: {exc}")
PY

backend_pid=""
studio_pid=""

# shellcheck disable=SC2329
stop_servers() {
  for pid in "$studio_pid" "$backend_pid"; do
    if [[ -n "$pid" ]]; then
      kill "$pid" 2>/dev/null || true
    fi
  done
  wait 2>/dev/null || true
}

trap 'stop_servers' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$python_bin" -m uvicorn deltarag.interfaces.api:app \
  --host "$DELTARAG_HOST" --port "$DELTARAG_PORT" --reload --reload-dir src --no-proxy-headers &
backend_pid=$!

(
  cd frontend
  exec node node_modules/vite/bin/vite.js --host "$DELTARAG_HOST" --port "$studio_port" --strictPort
) &
studio_pid=$!

studio_url="http://$DELTARAG_HOST:$studio_port"
status_url="$studio_url/api/v1/auth/status"
printf '\nWaiting for Studio and API at %s/login ...\n' "$studio_url"

servers_running() {
  if ! kill -0 "$backend_pid" 2>/dev/null; then
    printf 'The API stopped. Check the output above.\n' >&2
    return 1
  fi
  if ! kill -0 "$studio_pid" 2>/dev/null; then
    printf 'Studio stopped. Check the output above.\n' >&2
    return 1
  fi
}

deadline=$((SECONDS + 120))
while ! curl --noproxy '*' --fail --silent --max-time 1 "$status_url" >/dev/null; do
  servers_running
  if (( SECONDS >= deadline )); then
    printf 'Studio could not reach the API within 120 seconds. Check the output above.\n' >&2
    exit 1
  fi
  sleep 1
done

printf '\nStudio: %s/login\nAPI:    http://%s:%s/docs\nData:   %s\nPress Ctrl+C to stop both servers.\n\n' \
  "$studio_url" "$DELTARAG_HOST" "$DELTARAG_PORT" "$data_dir"

while servers_running; do
  sleep 1
done
exit 1
