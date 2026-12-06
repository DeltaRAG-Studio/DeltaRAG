#!/usr/bin/env sh
# DeltaRAG one-command launcher for macOS, Linux and Windows (Git Bash / WSL).
#
#   curl -fsSL .../deploy.sh | sh          # not supported: the repo must be checked out
#   ./scripts/deploy.sh                     # lightweight: API + Studio only, SQLite
#   ./scripts/deploy.sh --full              # enterprise stack: PostgreSQL, Qdrant, RustFS, Redis
#   ./scripts/deploy.sh --port 9090
#   ./scripts/deploy.sh --stop
#   ./scripts/deploy.sh --status
#   ./scripts/deploy.sh --logs
#
# Everything runs through Docker Compose v2. Nothing else is installed on the host.
set -eu

REPO_ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$REPO_ROOT"

MODE="lite"
PORT="${DELTARAG_APP_PORT:-8080}"
BIND_HOST="${DELTARAG_APP_BIND_HOST:-127.0.0.1}"
DATA_DIR="${DELTARAG_DATA_DIR:-}"
ACTION="up"
BUILD=1
FOLLOW=0
PROFILE=""

usage() {
  cat <<'EOF'
DeltaRAG launcher

  --lite             only DeltaRAG itself: API + Studio, SQLite, local blobs (default)
  --full             enterprise stack: PostgreSQL/ParadeDB + Qdrant + RustFS + Redis
  --vllm             with --full, also start the local vLLM GPU profile
  --port <port>      host port for Studio/API (default 8080, or $DELTARAG_APP_PORT)
  --bind <host>      bind address (default 127.0.0.1)
  --data-dir <path>  data directory (lite: ./data/lite, full: ./data)
  --no-build         reuse the existing image instead of rebuilding
  --stop             stop the stack (keeps ./data)
  --status           show container status
  --logs             follow logs
  -h, --help         this text
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --lite) MODE="lite" ;;
    --full) MODE="full" ;;
    --vllm) PROFILE="vllm" ;;
    --port) shift; PORT="${1:?--port needs a value}" ;;
    --bind) shift; BIND_HOST="${1:?--bind needs a value}" ;;
    --data-dir) shift; DATA_DIR="${1:?--data-dir needs a value}" ;;
    --no-build) BUILD=0 ;;
    --stop) ACTION="stop" ;;
    --status) ACTION="status" ;;
    --logs) ACTION="logs"; FOLLOW=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
  shift
done

if command -v docker >/dev/null 2>&1; then
  :
else
  echo "Docker is required. Install Docker Engine or Docker Desktop (https://docs.docker.com/engine/install/)." >&2
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
else
  echo "The Docker Compose plugin is required (https://docs.docker.com/compose/install/)." >&2
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Cannot reach the Docker daemon. Make sure Docker is running and the current user can access it." >&2
  exit 1
fi

if [ "$MODE" = "lite" ]; then
  COMPOSE_FILE="docker-compose.lite.yml"
  DATA_DIR="${DATA_DIR:-./data/lite}"
  if [ -n "$PROFILE" ]; then echo "--vllm requires --full." >&2; exit 2; fi
else
  COMPOSE_FILE="docker-compose.yml"
  DATA_DIR="${DATA_DIR:-./data}"
fi

compose() {
  DELTARAG_APP_PORT="$PORT" \
  DELTARAG_APP_BIND_HOST="$BIND_HOST" \
  DELTARAG_DATA_DIR="$DATA_DIR" \
    $COMPOSE -f "$COMPOSE_FILE" ${PROFILE:+--profile "$PROFILE"} "$@"
}

case "$ACTION" in
  stop)
    echo "Stopping DeltaRAG ($MODE mode)…"
    compose down
    echo "Stopped. Data in $DATA_DIR is preserved."
    ;;
  status)
    compose ps
    ;;
  logs)
    if [ "$FOLLOW" -eq 1 ]; then compose logs -f --tail=120; else compose logs --tail=120; fi
    ;;
  up)
    if [ "$MODE" = "full" ]; then
      echo "Starting DeltaRAG with the enterprise stack (PostgreSQL/ParadeDB, Qdrant, RustFS, Redis)…"
    else
      echo "Starting DeltaRAG in lightweight mode (single container, SQLite)…"
    fi
    mkdir -p "$DATA_DIR"
    if [ "$BUILD" -eq 1 ]; then
      compose up -d --build --wait --wait-timeout 180
    else
      compose up -d --wait --wait-timeout 180
    fi
    echo "DeltaRAG is ready on port $PORT. Open http://localhost:$PORT"
    echo "Mode: $MODE · data: $DATA_DIR"
    if [ "$MODE" = "lite" ] && [ -s "$DATA_DIR/.bootstrap-token" ]; then
      echo "For first-run registration, find the bootstrap token in $DATA_DIR/.bootstrap-token."
    fi
    ;;
esac
