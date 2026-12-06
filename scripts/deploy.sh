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
UPGRADE=0
VERSION="latest"
TRANSITION=0
COMPONENTS=""
PLAN=0

usage() {
  cat <<'EOF'
DeltaRAG launcher

  --lite             only DeltaRAG itself: API + Studio, SQLite, local blobs (default)
  --full             enterprise stack: PostgreSQL/ParadeDB + Qdrant + RustFS + Redis
  --vllm             with --full, also start the local vLLM GPU profile
  --upgrade          pull a published GHCR image and recreate the app in place
  --version <tag>    target for --upgrade (default latest)
  --lite-to-full     preserve Lite data and add selected Full services
  --components <csv> with --lite-to-full: postgres,qdrant,rustfs,redis,vllm,ollama
  --plan             print the resulting deployment without changing it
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
    --upgrade) UPGRADE=1 ;;
    --version) shift; VERSION="${1:?--version needs a tag}"; UPGRADE=1 ;;
    --lite-to-full) TRANSITION=1 ;;
    --components) shift; COMPONENTS="${1:?--components needs a list}" ;;
    --plan) PLAN=1 ;;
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

if [ "$TRANSITION" -eq 1 ] && { [ "$MODE" != "lite" ] || [ "$ACTION" != "up" ]; }; then
  echo "--lite-to-full must be used on a Lite deployment with the start action." >&2
  exit 2
fi
if [ "$UPGRADE" -eq 1 ] && [ "$ACTION" != "up" ]; then
  echo "--upgrade requires the start action." >&2
  exit 2
fi
if [ -n "$COMPONENTS" ] && [ "$TRANSITION" -ne 1 ]; then
  echo "--components requires --lite-to-full." >&2
  exit 2
fi
if [ "$UPGRADE" -eq 1 ] && ! printf '%s\n' "$VERSION" | grep -Eq '^(latest|v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?)$'; then
  echo "Supply a published version tag such as v0.2.4." >&2
  exit 2
fi

if [ "$MODE" = "lite" ]; then
  COMPOSE_FILE="docker-compose.lite.yml"
  DATA_DIR="${DATA_DIR:-./data/lite}"
else
  COMPOSE_FILE="docker-compose.yml"
  DATA_DIR="${DATA_DIR:-./data}"
fi

STATE="$DATA_DIR/.deployment-components"
PENDING="$DATA_DIR/.deployment-components.pending"
IMAGE_STATE="$DATA_DIR/.deployment-image"
if [ "$MODE" = "lite" ]; then
  if [ "$TRANSITION" -eq 1 ]; then
    COMPONENTS="${COMPONENTS:-postgres,qdrant,rustfs,redis}"
    case ",$COMPONENTS," in
      *,vllm,*) ;;
      *) if [ "$PROFILE" = "vllm" ]; then COMPONENTS="$COMPONENTS,vllm"; fi ;;
    esac
    if [ -s "$STATE" ] && [ "$(cat "$STATE")" != "$COMPONENTS" ]; then
      echo "This Lite database was already converted. Keep its existing component selection." >&2
      exit 2
    fi
    if [ -s "$PENDING" ] && [ "$(cat "$PENDING")" != "$COMPONENTS" ]; then
      echo "Resume the interrupted transition with its original component selection." >&2
      exit 2
    fi
  elif [ -s "$STATE" ]; then
    COMPONENTS="$(cat "$STATE")"
  elif [ -s "$PENDING" ] && [ "$ACTION" = "up" ]; then
    echo "A transition is pending. Resume with --lite-to-full and the original --components." >&2
    exit 2
  fi
fi

SERVICES=""
if [ -n "$COMPONENTS" ]; then
  MODE="transition"
  COMPOSE_FILE="docker-compose.yml"
  DELTARAG_TRANSITION_STORAGE=sqlite
  DELTARAG_VECTOR_BACKEND=embedded
  DELTARAG_OBJECT_STORE=local
  DELTARAG_CACHE_BACKEND=memory
  remaining="$COMPONENTS"
  while [ -n "$remaining" ]; do
    component="${remaining%%,*}"
    case "$remaining" in
      *,*) remaining="${remaining#*,}"; [ -n "$remaining" ] || remaining=" " ;;
      *) remaining="" ;;
    esac
    case "$component" in
      postgres) DELTARAG_TRANSITION_STORAGE=postgres ;;
      qdrant) DELTARAG_TRANSITION_STORAGE=postgres; DELTARAG_VECTOR_BACKEND=qdrant ;;
      rustfs) DELTARAG_OBJECT_STORE=rustfs_s3 ;;
      redis) DELTARAG_CACHE_BACKEND=redis ;;
      vllm) SERVICES="$SERVICES vllm-embedding vllm-reranker vllm-llm" ;;
      ollama) SERVICES="$SERVICES ollama" ;;
      *) echo "Unknown component: $component" >&2; exit 2 ;;
    esac
  done
  [ "$DELTARAG_TRANSITION_STORAGE" != postgres ] || SERVICES="$SERVICES paradedb"
  [ "$DELTARAG_VECTOR_BACKEND" != qdrant ] || SERVICES="$SERVICES qdrant"
  [ "$DELTARAG_OBJECT_STORE" != rustfs_s3 ] || SERVICES="$SERVICES rustfs"
  [ "$DELTARAG_CACHE_BACKEND" != redis ] || SERVICES="$SERVICES redis"
  export DELTARAG_TRANSITION_STORAGE DELTARAG_VECTOR_BACKEND DELTARAG_OBJECT_STORE DELTARAG_CACHE_BACKEND
elif [ "$MODE" = "full" ]; then
  SERVICES=" paradedb"
  if [ "$PROFILE" = "vllm" ]; then SERVICES="$SERVICES vllm-embedding vllm-reranker vllm-llm"; fi
elif [ -n "$PROFILE" ]; then
  echo "--vllm requires --full or --lite-to-full --components vllm." >&2
  exit 2
fi

if [ "$UPGRADE" -eq 1 ]; then
  DELTARAG_IMAGE="ghcr.io/deltarag-studio/deltarag:$VERSION"
  BUILD=0
elif [ -s "$IMAGE_STATE" ]; then
  DELTARAG_IMAGE="$(cat "$IMAGE_STATE")"
  BUILD=0
fi
export DELTARAG_IMAGE DELTARAG_APP_PORT="$PORT" DELTARAG_APP_BIND_HOST="$BIND_HOST" DELTARAG_DATA_DIR="$DATA_DIR"

if [ "$PLAN" -eq 1 ]; then
  printf 'mode=%s\ndata=%s\nservices=app%s\nimage=%s\n' "$MODE" "$DATA_DIR" "$SERVICES" "${DELTARAG_IMAGE:-local build}"
  exit 0
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker with the Compose v2 plugin is required." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Cannot reach the Docker daemon." >&2
  exit 1
fi

compose() {
  if [ "$MODE" = "transition" ]; then
    docker compose -p "${COMPOSE_PROJECT_NAME:-deltarag-lite}" -f "$COMPOSE_FILE"       -f docker-compose.transition.yml --profile enterprise --profile vllm --profile ollama "$@"
  else
    docker compose -f "$COMPOSE_FILE" ${PROFILE:+--profile "$PROFILE"} "$@"
  fi
}

transition_start() {
  # The selected names are fixed above. Expanding the list passes each service as a separate argument.
  if [ "$TRANSITION" -eq 1 ] && [ ! -s "$STATE" ]; then
    if [ ! -s "$DATA_DIR/deltarag.db" ]; then
      echo "No Lite database found in $DATA_DIR." >&2
      exit 1
    fi
    if [ "$BUILD" -eq 1 ]; then compose build app; fi
    if [ -n "$SERVICES" ]; then
      compose up -d --no-deps --wait --wait-timeout 180 $SERVICES
    fi
    printf '%s\n' "$COMPONENTS" > "$PENDING"
    docker compose -f docker-compose.lite.yml stop app
    if ! compose run --rm --no-deps --entrypoint python       -v "$REPO_ROOT/scripts/migrate_lite.py:/app/migrate_lite.py:ro" app /app/migrate_lite.py; then
      echo "Migration did not finish. Lite is stopped. Resume this command after correcting the error." >&2
      exit 1
    fi
    compose up -d --no-deps --no-build --wait --wait-timeout 180 app
    mv "$PENDING" "$STATE"
    return
  fi
  if [ -n "$SERVICES" ]; then
    compose up -d --no-deps --wait --wait-timeout 180 $SERVICES
  fi
  compose up -d --no-deps "$@" --wait --wait-timeout 180 app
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
    mkdir -p "$DATA_DIR"
    if [ "$UPGRADE" -eq 1 ]; then
      docker pull "$DELTARAG_IMAGE"
    fi
    BUILD_FLAG="--no-build"
    if [ "$BUILD" -eq 1 ]; then BUILD_FLAG="--build"; fi
    if [ "$MODE" = "transition" ]; then
      transition_start "$BUILD_FLAG"
    else
      compose up -d "$BUILD_FLAG" --wait --wait-timeout 180
    fi
    if [ "$UPGRADE" -eq 1 ]; then
      printf '%s\n' "$DELTARAG_IMAGE" > "$IMAGE_STATE.tmp"
      mv "$IMAGE_STATE.tmp" "$IMAGE_STATE"
    fi
    echo "DeltaRAG is ready on port $PORT. Open http://localhost:$PORT"
    echo "Mode: $MODE · data: $DATA_DIR"
    if [ -s "$DATA_DIR/.bootstrap-token" ]; then
      echo "For first-run registration, find the bootstrap token in $DATA_DIR/.bootstrap-token."
    fi
    ;;
esac
