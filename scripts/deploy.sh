#!/usr/bin/env sh
# DeltaRAG one-command launcher for macOS, Linux and Windows (Git Bash / WSL).
#
#   curl -fsSL .../deploy.sh | sh          # not supported: the repo must be checked out
#   ./scripts/deploy.sh                     # lightweight: API + Studio only, SQLite
#   ./scripts/deploy.sh --demo              # online demo sandbox: Lite + Mock, zero API cost
#   ./scripts/deploy.sh --demo-full         # online demo entry on the Full enterprise stack
#   ./scripts/deploy.sh --demo --proxy nginx
#   ./scripts/deploy.sh --full              # enterprise stack: PostgreSQL, Qdrant, RustFS, Redis
#   ./scripts/deploy.sh --upgrade           # upgrade in place to latest GHCR image
#   ./scripts/deploy.sh --upgrade --version latest
#   ./scripts/deploy.sh --auto-update       # poll GitHub Releases every 60 min and auto-upgrade
#   ./scripts/deploy.sh --auto-sync         # optionally fetch origin/main and merge it locally
#   ./scripts/deploy.sh --port 9090
#   ./scripts/deploy.sh --stop
#   ./scripts/deploy.sh --status
#   ./scripts/deploy.sh --logs
#
# Everything runs through Docker Compose v2. Nothing else is installed on the host.
set -eu

REPO_ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
SYNC_ROOT="${DELTARAG_SYNC_ROOT:-$REPO_ROOT}"
cd "$REPO_ROOT"
. "$REPO_ROOT/scripts/deploy_ops.sh"
. "$REPO_ROOT/scripts/deploy_wizard.sh"

MODE="lite"
PORT="${DELTARAG_APP_PORT:-18080}"
BIND_HOST="${DELTARAG_APP_BIND_HOST:-127.0.0.1}"
DATA_DIR="${DELTARAG_DATA_DIR:-}"
ACTION="up"
BUILD=1
FOLLOW=0
PROFILE=""
PROXY=""
DOMAIN="${DELTARAG_DOMAIN:-}"
OLLAMA=0
PURGE_DATA=0
RESTORE_PATH=""
WIZARD=0
AUTO_TAG=""
PUBLIC_DEPLOYMENT=0
UPGRADE=0
VERSION="latest"
TRANSITION=0
COMPONENTS=""
PLAN=0
INTERVAL=60
SCHEDULER="auto"
ASSUME_YES=0
AUTO_SYNC=0
RELEASE_REPO="${DELTARAG_RELEASE_REPO:-DeltaRAG-Studio/DeltaRAG}"
RELEASE_API_URL="${DELTARAG_RELEASE_API_URL:-}"
DOCLING_SERVE_IMAGE="ghcr.io/docling-project/docling-serve:v1.41.0"
USE_DOCLING=0

usage() {
  cat <<'EOF'
DeltaRAG launcher (works across Lite, Demo, Full, and Lite-to-Full deployments)

  --lite                 only DeltaRAG itself: API + Studio, SQLite, local blobs (default)
  --demo                 online demo sandbox: Lite + Mock models, preloaded KBs, zero API cost
  --demo-full            online demo entry on the Full stack: production on PostgreSQL/Qdrant/RustFS/Redis, sandbox on SQLite + Mock
  --proxy <name>         start a reverse proxy in Lite, Full or Demo: caddy | nginx
  --domain <host>        public hostname for Caddy automatic HTTPS
  --full                 enterprise stack: PostgreSQL/ParadeDB + Qdrant + RustFS + Redis
  --vllm                 with --full, also start the local vLLM GPU profile
  --ollama               start the Ollama profile in Lite or Full
  --backup               save the database and local blobs under the data directory
  --restore <path>       restore from the given backup directory
  --uninstall            remove deployment containers and preserve data and volumes
  --purge-data           with --uninstall, also delete data and volumes after confirmation
  --wizard               guide interactive setup
  --upgrade              pull a published GHCR image and recreate the app in place (default: latest)
  --latest               shorthand for --upgrade --version latest
  --version <tag>        target for --upgrade: latest or vX.Y.Z (default: latest)
  --lite-to-full         preserve Lite data and add selected Full services
  --components <csv>     with --full or --lite-to-full: postgres,qdrant,rustfs,redis,vllm,ollama,docling
  --auto-update          install persistent background auto-update (polls GitHub Releases every 60 min)
  --auto-update-disable  stop and remove the background schedule, including repository sync
  --auto-sync-disable    same as --auto-update-disable
  --auto-update-status   show auto-update scheduler status, current version, and recent log lines
  --auto-update-once     run a single release check and upgrade if a newer GitHub Release exists
  --auto-sync            also install a schedule that fetches origin/main and merges it into this checkout
  --auto-sync-once       fetch origin/main once and merge it; leave a dirty tree or a conflict unchanged
  --interval <minutes>   polling interval for --auto-update and --auto-sync (default: 60)
  --scheduler <kind>     scheduler backend for --auto-update: auto | systemd | launchd | cron
  -y, --yes              confirm auto-update setup or --uninstall --purge-data
  --plan                 print the resulting deployment or auto-update plan without changing it
  --port <port>          host port for Studio/API (default 18080, or $DELTARAG_APP_PORT)
  --bind <host>          bind address (default 127.0.0.1)
  --data-dir <path>      data directory (lite: ./data/lite, demo: ./data/demo, full: ./data)
  --no-build             reuse the existing image instead of rebuilding
  --stop                 stop the stack (keeps ./data)
  --status               show container status
  --logs                 follow logs
  -h, --help             this text
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --lite) MODE="lite" ;;
    --demo) MODE="demo" ;;
    --demo-full) MODE="demo-full" ;;
    --proxy) shift; PROXY="${1:?--proxy needs caddy or nginx}" ;;
    --domain) shift; DOMAIN="${1:?--domain needs a hostname}" ;;
    --full) MODE="full" ;;
    --vllm) PROFILE="vllm" ;;
    --ollama) OLLAMA=1 ;;
    --backup) ACTION="backup" ;;
    --restore) shift; RESTORE_PATH="${1:?--restore needs a backup directory}"; ACTION="restore" ;;
    --uninstall) ACTION="uninstall" ;;
    --purge-data) PURGE_DATA=1 ;;
    --wizard) WIZARD=1 ;;
    --upgrade) UPGRADE=1 ;;
    --latest) UPGRADE=1; VERSION="latest" ;;
    --version) shift; VERSION="${1:?--version needs a tag}"; UPGRADE=1 ;;
    --lite-to-full) TRANSITION=1 ;;
    --components) shift; COMPONENTS="${1:?--components needs a list}" ;;
    --auto-update) ACTION="auto-update-enable" ;;
    --auto-update-disable|--auto-sync-disable) ACTION="auto-update-disable" ;;
    --auto-update-status) ACTION="auto-update-status" ;;
    --auto-update-once) ACTION="auto-update-once" ;;
    --auto-sync) AUTO_SYNC=1; if [ "$ACTION" = up ]; then ACTION="auto-sync-enable"; fi ;;
    --auto-sync-once) AUTO_SYNC=1; if [ "$ACTION" = up ]; then ACTION="auto-sync-once"; fi ;;
    --interval) shift; INTERVAL="${1:?--interval needs minutes}" ;;
    --scheduler) shift; SCHEDULER="${1:?--scheduler needs auto|systemd|launchd|cron}" ;;
    -y|--yes) ASSUME_YES=1 ;;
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
case "$PROXY" in
  ""|caddy|nginx) ;;
  *) echo "--proxy must be caddy or nginx." >&2; exit 2 ;;
esac
if [ "$MODE" = demo ]; then DOMAIN="${DOMAIN:-${DEMO_DOMAIN:-}}"; fi
if [ -n "$DOMAIN" ] && ! printf '%s\n' "$DOMAIN" | grep -Eq '^([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?$'; then
  echo "--domain requires a hostname such as rag.example.com." >&2
  exit 2
fi
if [ "$PURGE_DATA" -eq 1 ] && [ "$ACTION" != uninstall ]; then
  echo "--purge-data requires --uninstall." >&2
  exit 2
fi
if ! printf '%s\n' "$PORT" | grep -Eq '^[0-9]{1,5}$' || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  echo "--port must be between 1 and 65535." >&2
  exit 2
fi
if [ "$UPGRADE" -eq 1 ] && [ "$ACTION" != "up" ]; then
  echo "--upgrade requires the start action." >&2
  exit 2
fi
if [ -n "$COMPONENTS" ] && [ "$TRANSITION" -ne 1 ] && [ "$MODE" != full ]; then
  echo "--components requires --full or --lite-to-full." >&2
  exit 2
fi
if [ "$UPGRADE" -eq 1 ] && ! printf '%s\n' "$VERSION" | grep -Eq '^(latest|v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?)$'; then
  echo "Supply 'latest' or a published version tag such as v0.2.5." >&2
  exit 2
fi
if ! printf '%s\n' "$INTERVAL" | grep -Eq '^[0-9]+$' || [ "$INTERVAL" -lt 1 ]; then
  echo "--interval must be a positive integer (minutes)." >&2
  exit 2
fi
case "$SCHEDULER" in
  auto|systemd|launchd|cron) ;;
  *) echo "--scheduler must be one of: auto, systemd, launchd, cron." >&2; exit 2 ;;
esac

ORIG_MODE="$MODE"
if [ "$MODE" = "lite" ]; then
  COMPOSE_FILE="docker-compose.lite.yml"
  DATA_DIR="${DATA_DIR:-./data/lite}"
elif [ "$MODE" = "demo" ]; then
  COMPOSE_FILE="docker-compose.demo.yml"
  DATA_DIR="${DATA_DIR:-${DELTARAG_DEMO_DATA_DIR:-./data/demo}}"
elif [ "$MODE" = "demo-full" ]; then
  COMPOSE_FILE="docker-compose.demo-full.yml"
  DATA_DIR="${DATA_DIR:-${DELTARAG_DEMO_FULL_DATA_DIR:-./data/demo-full}}"
else
  COMPOSE_FILE="docker-compose.yml"
  DATA_DIR="${DATA_DIR:-./data}"
fi

# Resolve absolute data directory path for background schedulers
case "$DATA_DIR" in
  /*) DATA_DIR_ABS="$DATA_DIR" ;;
  *) DATA_DIR_ABS="$REPO_ROOT/${DATA_DIR#./}" ;;
esac

STATE="$DATA_DIR/.deployment-components"
PENDING="$DATA_DIR/.deployment-components.pending"
IMAGE_STATE="$DATA_DIR/.deployment-image"
VERSION_STATE="$DATA_DIR/.deployment-version"
DEPLOY_ENV="$DATA_DIR_ABS/.env.deploy"
FAILED_TAGS="$DATA_DIR_ABS/.autoupdate-failed"
AUTOUPDATE_LOG="$DATA_DIR_ABS/autoupdate.log"
AUTOUPDATE_LOCK="$DATA_DIR_ABS/.autoupdate.lock"
AUTOUPDATE_RUNNER="$DATA_DIR_ABS/.autoupdate-runner.sh"

if [ "$MODE" = "lite" ]; then
  if [ "$TRANSITION" -eq 1 ]; then
    COMPONENTS="${COMPONENTS:-postgres,qdrant,rustfs,redis}"
    case ",$COMPONENTS," in
      *,ollama,*) ;;
      *) if [ "$OLLAMA" -eq 1 ]; then COMPONENTS="$COMPONENTS,ollama"; fi ;;
    esac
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
DELTARAG_BUILD_TARGET=runtime
if [ "$ORIG_MODE" = full ] && [ -z "$COMPONENTS" ] && [ -s "$STATE" ]; then
  COMPONENTS=$(cat "$STATE")
fi
if [ -n "$COMPONENTS" ]; then
  if [ "$ORIG_MODE" = lite ]; then MODE="transition"; fi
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
      vllm) PROFILE=vllm ;;
      ollama) OLLAMA=1 ;;
      docling) USE_DOCLING=1 ;;
      *) echo "Unknown component: $component" >&2; exit 2 ;;
    esac
  done
  if [ "$ORIG_MODE" = full ] && [ "$DELTARAG_TRANSITION_STORAGE" != postgres ]; then
    echo "--full --components requires postgres." >&2
    exit 2
  fi
  [ "$DELTARAG_TRANSITION_STORAGE" != postgres ] || SERVICES="$SERVICES paradedb"
  [ "$DELTARAG_VECTOR_BACKEND" != qdrant ] || SERVICES="$SERVICES qdrant"
  [ "$DELTARAG_OBJECT_STORE" != rustfs_s3 ] || SERVICES="$SERVICES rustfs"
  [ "$DELTARAG_CACHE_BACKEND" != redis ] || SERVICES="$SERVICES redis"
  if [ "$USE_DOCLING" -eq 1 ]; then
    SERVICES="$SERVICES docling"
    DELTARAG_DOCLING_SERVE_URL="http://docling:5001"
    export DELTARAG_DOCLING_SERVE_URL
  else
    unset DELTARAG_DOCLING_SERVE_URL
  fi
  export DELTARAG_TRANSITION_STORAGE DELTARAG_VECTOR_BACKEND DELTARAG_OBJECT_STORE DELTARAG_CACHE_BACKEND
elif [ "$MODE" = "full" ]; then
  SERVICES=" paradedb qdrant rustfs redis"
elif [ "$MODE" = "demo-full" ]; then
  # docker-compose.demo-full.yml already declares every backing service without
  # a profile gate, so the start action only has to bring them up in order.
  SERVICES=" paradedb qdrant rustfs redis"
fi
if [ "$USE_DOCLING" -ne 1 ]; then
  unset DELTARAG_DOCLING_SERVE_URL
fi
if [ "$MODE" = demo ] || [ "$MODE" = demo-full ]; then
  if [ -n "$PROFILE" ] || [ "$OLLAMA" -eq 1 ]; then
    echo "Demo mode uses mock models and cannot start vLLM or Ollama." >&2
    exit 2
  fi
fi
if [ "$PROFILE" = vllm ]; then
  if [ "$MODE" = lite ]; then
    echo "--vllm requires --full or --lite-to-full --components vllm." >&2
    exit 2
  fi
  if [ "$PLAN" -eq 0 ] && [ "$ACTION" = up ]; then check_vllm; fi
  SERVICES="$SERVICES vllm-embedding vllm-reranker vllm-llm"
fi
if [ "$OLLAMA" -eq 1 ]; then SERVICES="$SERVICES ollama"; fi
BACKING_SERVICES="$SERVICES"
if [ -n "$PROXY" ]; then SERVICES="$SERVICES $PROXY"; fi

if [ "$UPGRADE" -eq 1 ]; then
  DELTARAG_IMAGE="ghcr.io/deltarag-studio/deltarag:$VERSION"
  BUILD=0
elif [ -s "$IMAGE_STATE" ]; then
  DELTARAG_IMAGE="$(cat "$IMAGE_STATE")"
  BUILD=0
fi
export DELTARAG_BUILD_TARGET
case "$BIND_HOST" in
  localhost) APP_BIND=127.0.0.1 ;;
  *:*) case "$BIND_HOST" in \[*\]) APP_BIND="$BIND_HOST" ;; *) APP_BIND="[$BIND_HOST]" ;; esac ;;
  *) APP_BIND="$BIND_HOST" ;;
esac
export DELTARAG_IMAGE DELTARAG_APP_PORT="$PORT" DELTARAG_APP_BIND_HOST="$APP_BIND" DELTARAG_DATA_DIR="$DATA_DIR_ABS"
if [ "$MODE" = demo ]; then export DELTARAG_DEMO_DATA_DIR="$DATA_DIR_ABS"; fi
if [ -n "$DOMAIN" ] || [ "$PROXY" = caddy ]; then export DELTARAG_COOKIE_SECURE=true; fi
if [ -n "$PROXY" ]; then
  export DELTARAG_DOMAIN="${DOMAIN:-localhost}"
  if [ -n "$DOMAIN" ] && is_loopback "$BIND_HOST"; then
    export DELTARAG_PROXY_BIND_HOST="${DELTARAG_PROXY_BIND_HOST:-0.0.0.0}"
  else
    export DELTARAG_PROXY_BIND_HOST="${DELTARAG_PROXY_BIND_HOST:-$APP_BIND}"
  fi
  if [ "$MODE" = demo ] && [ "$PROXY" = nginx ]; then
    export DELTARAG_NGINX_CONFIG=./deploy/demo/nginx.conf
  fi
fi
if [ -n "$RESTORE_PATH" ]; then
  case "$RESTORE_PATH" in /*) ;; *) RESTORE_PATH="$REPO_ROOT/$RESTORE_PATH" ;; esac
fi

# --- Auto-update helpers (cross-OS: macOS launchd, Linux systemd user timer, cron) ---

OS_NAME=$(uname -s 2>/dev/null || echo "Unknown")
AUTOUPDATE_SLUG=$(printf '%s-%s' "$ORIG_MODE" "${DATA_DIR#./}" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9]/-/g; s/--*/-/g; s/^-//; s/-$//')
[ -n "$AUTOUPDATE_SLUG" ] || AUTOUPDATE_SLUG="default"
LAUNCHD_LABEL="io.deltarag.autoupdate.$AUTOUPDATE_SLUG"
LAUNCHD_PLIST="${HOME:-/tmp}/Library/LaunchAgents/$LAUNCHD_LABEL.plist"
SYSTEMD_UNIT="deltarag-autoupdate-$AUTOUPDATE_SLUG"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-${HOME:-/tmp}/.config}/systemd/user"
CRON_TAG="# deltarag-autoupdate:$AUTOUPDATE_SLUG"

detect_scheduler() {
  if [ "$SCHEDULER" != "auto" ]; then
    printf '%s\n' "$SCHEDULER"
    return
  fi
  case "$OS_NAME" in
    Darwin)
      if command -v launchctl >/dev/null 2>&1; then
        printf 'launchd\n'
      elif command -v crontab >/dev/null 2>&1; then
        printf 'cron\n'
      else
        printf 'unsupported\n'
      fi
      ;;
    Linux)
      if command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
        printf 'systemd\n'
      elif command -v crontab >/dev/null 2>&1; then
        printf 'cron\n'
      else
        printf 'unsupported\n'
      fi
      ;;
    MINGW*|MSYS*|CYGWIN*)
      if command -v crontab >/dev/null 2>&1; then
        printf 'cron\n'
      else
        printf 'windows-powershell\n'
      fi
      ;;
    *)
      if command -v crontab >/dev/null 2>&1; then
        printf 'cron\n'
      else
        printf 'unsupported\n'
      fi
      ;;
  esac
}

shell_quote() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

xml_escape() {
  printf '%s' "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'
}

write_autoupdate_runner() {
  tick_cmd=$(build_tick_command)
  mkdir -p "$DATA_DIR_ABS"
  {
    printf '#!/bin/sh\nset -eu\n'
    # The installed runner expands its own PATH and home directory.
    # shellcheck disable=SC2016
    printf 'export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${HOME:-/root}/.docker/bin:${HOME:-/root}/.orbstack/bin:$PATH"\n'
    if [ -n "${DELTARAG_COOKIE_SECURE:-}" ]; then
      printf 'export DELTARAG_COOKIE_SECURE=%s\n' "$(shell_quote "$DELTARAG_COOKIE_SECURE")"
    fi
    if [ -n "${DELTARAG_RELEASE_REPO:-}" ]; then
      printf 'export DELTARAG_RELEASE_REPO=%s\n' "$(shell_quote "$DELTARAG_RELEASE_REPO")"
    fi
    if [ -n "${DELTARAG_RELEASE_API_URL:-}" ]; then
      printf 'export DELTARAG_RELEASE_API_URL=%s\n' "$(shell_quote "$DELTARAG_RELEASE_API_URL")"
    fi
    printf 'exec %s\n' "$tick_cmd"
  } > "$AUTOUPDATE_RUNNER.tmp"
  chmod 700 "$AUTOUPDATE_RUNNER.tmp"
  mv "$AUTOUPDATE_RUNNER.tmp" "$AUTOUPDATE_RUNNER"
}

build_tick_command() {
  cmd="sh $(shell_quote "$REPO_ROOT/scripts/deploy.sh") --$ORIG_MODE"
  if [ -n "$PROXY" ]; then cmd="$cmd --proxy $(shell_quote "$PROXY")"; fi
  if [ -n "$DOMAIN" ]; then cmd="$cmd --domain $(shell_quote "$DOMAIN")"; fi
  if [ "$ORIG_MODE" = full ] && [ -n "$COMPONENTS" ]; then
    cmd="$cmd --components $(shell_quote "$COMPONENTS")"
  fi
  if [ "$PROFILE" = vllm ]; then cmd="$cmd --vllm"; fi
  if [ "$OLLAMA" -eq 1 ]; then cmd="$cmd --ollama"; fi
  cmd="$cmd --port $(shell_quote "$PORT") --bind $(shell_quote "$BIND_HOST") --data-dir $(shell_quote "$DATA_DIR_ABS")"
  if [ "$AUTO_SYNC" -eq 1 ]; then
    cmd="$cmd --auto-sync-once"
  fi
  case "$ACTION" in
    auto-sync-enable|auto-sync-once) ;;
    *) cmd="$cmd --auto-update-once" ;;
  esac
  printf '%s\n' "$cmd"
}

scheduler_target_path() {
  case "$1" in
    launchd) printf '%s\n' "$LAUNCHD_PLIST" ;;
    systemd) printf '%s/%s.timer\n' "$SYSTEMD_DIR" "$SYSTEMD_UNIT" ;;
    cron) printf 'user crontab (%s)\n' "$CRON_TAG" ;;
    windows-powershell) printf 'Windows Task Scheduler (use .\\scripts\\deploy.ps1 -AutoUpdate)\n' ;;
    *) printf 'none\n' ;;
  esac
}

autoupdate_log() {
  mkdir -p "$DATA_DIR_ABS"
  if [ -f "$AUTOUPDATE_LOG" ]; then
    log_size=$(wc -c < "$AUTOUPDATE_LOG" 2>/dev/null || echo 0)
    if [ "${log_size:-0}" -gt 2097152 ]; then
      mv -f "$AUTOUPDATE_LOG" "$AUTOUPDATE_LOG.1"
    fi
  fi
  line="[$(date -u '+%Y-%m-%dT%H:%M:%SZ')] $*"
  printf '%s\n' "$line" >> "$AUTOUPDATE_LOG"
  printf '%s\n' "$line"
}

is_valid_release_tag() {
  printf '%s\n' "$1" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$'
}

fetch_latest_release_tag() {
  tag=""
  # 1. Explicit API override (enterprise mirror / offline test harness)
  if [ -n "$RELEASE_API_URL" ]; then
    if command -v curl >/dev/null 2>&1; then
      body=$(curl -fsSL --max-time 15 -H 'Accept: application/vnd.github+json' "$RELEASE_API_URL" 2>/dev/null || true)
    elif command -v wget >/dev/null 2>&1; then
      body=$(wget -qO- --timeout=15 "$RELEASE_API_URL" 2>/dev/null || true)
    else
      return 1
    fi
    tag=$(printf '%s\n' "$body" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
    if [ -z "$tag" ]; then
      tag=$(printf '%s\n' "$body" | tr -d '\r\n ')
    fi
    is_valid_release_tag "$tag" && { printf '%s\n' "$tag"; return 0; }
    return 1
  fi

  # 2. Zero-quota redirect probe on github.com/<repo>/releases/latest
  if command -v curl >/dev/null 2>&1; then
    loc=$(curl -fsSI --max-time 15 "https://github.com/$RELEASE_REPO/releases/latest" 2>/dev/null | tr -d '\r' | sed -n 's/^[Ll]ocation:[[:space:]]*//p' | head -n 1)
    case "$loc" in
      */releases/tag/*)
        tag="${loc##*/releases/tag/}"
        tag="${tag%%[?#]*}"
        if is_valid_release_tag "$tag"; then
          printf '%s\n' "$tag"
          return 0
        fi
        ;;
    esac
    # 3. Fallback to GitHub Releases REST API
    body=$(curl -fsSL --max-time 15 -H 'Accept: application/vnd.github+json' -H 'User-Agent: DeltaRAG-Deploy/1.0' "https://api.github.com/repos/$RELEASE_REPO/releases/latest" 2>/dev/null || true)
    tag=$(printf '%s\n' "$body" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
    if is_valid_release_tag "$tag"; then
      printf '%s\n' "$tag"
      return 0
    fi
  elif command -v wget >/dev/null 2>&1; then
    body=$(wget -qO- --timeout=15 "https://api.github.com/repos/$RELEASE_REPO/releases/latest" 2>/dev/null || true)
    tag=$(printf '%s\n' "$body" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
    if is_valid_release_tag "$tag"; then
      printf '%s\n' "$tag"
      return 0
    fi
  fi
  return 1
}

read_current_version() {
  if [ -s "$VERSION_STATE" ]; then
    cur=$(tr -d '\r\n ' < "$VERSION_STATE")
    if is_valid_release_tag "$cur"; then
      printf '%s\n' "$cur"
      return 0
    fi
  fi
  if [ -s "$IMAGE_STATE" ]; then
    img=$(tr -d '\r\n ' < "$IMAGE_STATE")
    case "$img" in
      *:v*)
        cur="${img##*:}"
        cur="${cur%-docling}"
        if is_valid_release_tag "$cur"; then
          printf '%s\n' "$cur"
          return 0
        fi
        ;;
    esac
  fi
  if command -v curl >/dev/null 2>&1; then
    health=$(curl -fsS --max-time 3 "http://127.0.0.1:$PORT/api/v1/system/health" 2>/dev/null || true)
    ver=$(printf '%s\n' "$health" | sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
    if [ -n "$ver" ]; then
      case "$ver" in
        v*) ;;
        *) ver="v$ver" ;;
      esac
      if is_valid_release_tag "$ver"; then
        printf '%s\n' "$ver"
        return 0
      fi
    fi
  fi
  return 1
}

record_deployed_version() {
  target_tag="$1"
  if [ "$target_tag" = "latest" ]; then
    target_tag=$(compose exec -T app python -c 'from deltarag import __version__; print("v" + __version__)' 2>/dev/null || true)
    if ! is_valid_release_tag "$target_tag"; then
      target_tag=$(fetch_latest_release_tag 2>/dev/null || true)
    fi
  fi
  if is_valid_release_tag "$target_tag"; then
    mkdir -p "$DATA_DIR"
    printf '%s\n' "$target_tag" > "$VERSION_STATE.tmp"
    mv "$VERSION_STATE.tmp" "$VERSION_STATE"
  else
    rm -f "$VERSION_STATE"
  fi
}

confirm_background_install() {
  chosen="$1"
  target=$(scheduler_target_path "$chosen")
  tick_cmd=$(build_tick_command)
  if [ "$ACTION" = auto-sync-enable ]; then
    setup_title="DeltaRAG Repository Sync Setup"
    setup_source="origin/main in $SYNC_ROOT"
    setup_body="This will register a recurring background task that fetches origin/main and merges it into the local checkout. A dirty tree or a merge conflict is left unchanged."
  elif [ "$AUTO_SYNC" -eq 1 ]; then
    setup_title="DeltaRAG Auto-Update Setup"
    setup_source="${RELEASE_API_URL:-https://github.com/$RELEASE_REPO/releases/latest} and origin/main"
    setup_body="This will register a recurring background task that merges origin/main into the local checkout, then pulls new DeltaRAG GitHub Releases and restarts the app container."
  else
    setup_title="DeltaRAG Auto-Update Setup"
    setup_source="${RELEASE_API_URL:-https://github.com/$RELEASE_REPO/releases/latest}"
    setup_body="This will register a recurring background task on your host that automatically pulls new DeltaRAG GitHub Releases and restarts the app container when updates appear."
  fi
  cat <<EOF
$setup_title
  Mode:       $MODE (data: $DATA_DIR_ABS)
  Scheduler:  $chosen ($target)
  Schedule:   every $INTERVAL minute(s), persists across reboots/login
  Source:     $setup_source
  Command:    $tick_cmd
  Log file:   $AUTOUPDATE_LOG

$setup_body
EOF
  if [ "$ASSUME_YES" -eq 1 ]; then
    return 0
  fi
  if [ ! -t 0 ]; then
    echo "Refusing to register a background task without interactive confirmation. Re-run in a terminal or pass --yes." >&2
    exit 2
  fi
  if [ "$ACTION" = auto-sync-enable ]; then
    printf 'Allow DeltaRAG to install this background repository sync task? [y/N]: '
  else
    printf 'Allow DeltaRAG to install this background auto-update task? [y/N]: '
  fi
  read -r answer || answer=""
  case "$answer" in
    y|Y|yes|YES) return 0 ;;
    *) echo "Cancelled. No background task was installed."; exit 0 ;;
  esac
}

install_launchd() {
  write_autoupdate_runner
  interval_sec=$((INTERVAL * 60))
  mkdir -p "$(dirname "$LAUNCHD_PLIST")" "$DATA_DIR_ABS"
  cat > "$LAUNCHD_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$(xml_escape "$LAUNCHD_LABEL")</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>$(xml_escape "$AUTOUPDATE_RUNNER")</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$(xml_escape "$REPO_ROOT")</string>
  <key>RunAtLoad</key>
  <true/>
  <key>StartInterval</key>
  <integer>$interval_sec</integer>
  <key>StandardOutPath</key>
  <string>$(xml_escape "$AUTOUPDATE_LOG")</string>
  <key>StandardErrorPath</key>
  <string>$(xml_escape "$AUTOUPDATE_LOG")</string>
</dict>
</plist>
EOF
  uid=$(id -u)
  launchctl bootout "gui/$uid/$LAUNCHD_LABEL" >/dev/null 2>&1 || launchctl unload "$LAUNCHD_PLIST" >/dev/null 2>&1 || true
  if ! launchctl bootstrap "gui/$uid" "$LAUNCHD_PLIST" >/dev/null 2>&1; then
    launchctl load -w "$LAUNCHD_PLIST"
  fi
  echo "Auto-update enabled via macOS launchd ($LAUNCHD_PLIST)."
  echo "Logs: $AUTOUPDATE_LOG"
}

uninstall_launchd() {
  uid=$(id -u)
  launchctl bootout "gui/$uid/$LAUNCHD_LABEL" >/dev/null 2>&1 || launchctl unload "$LAUNCHD_PLIST" >/dev/null 2>&1 || true
  rm -f "$LAUNCHD_PLIST"
}

install_systemd() {
  write_autoupdate_runner
  mkdir -p "$SYSTEMD_DIR" "$DATA_DIR_ABS"
  cat > "$SYSTEMD_DIR/$SYSTEMD_UNIT.service" <<EOF
[Unit]
Description=DeltaRAG Auto-Update ($AUTOUPDATE_SLUG)
After=network-online.target docker.service

[Service]
Type=oneshot
WorkingDirectory=$REPO_ROOT
ExecStart=/bin/sh "$AUTOUPDATE_RUNNER"
EOF
  cat > "$SYSTEMD_DIR/$SYSTEMD_UNIT.timer" <<EOF
[Unit]
Description=Poll GitHub Releases every ${INTERVAL}m for DeltaRAG ($AUTOUPDATE_SLUG)

[Timer]
OnBootSec=2min
OnUnitActiveSec=${INTERVAL}min
Persistent=true
Unit=$SYSTEMD_UNIT.service

[Install]
WantedBy=timers.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now "$SYSTEMD_UNIT.timer"
  echo "Auto-update enabled via systemd user timer ($SYSTEMD_UNIT.timer)."
  echo "Logs: $AUTOUPDATE_LOG"
  echo "Tip: On headless Linux servers, run 'sudo loginctl enable-linger $USER' so user timers keep running after logout."
}

uninstall_systemd() {
  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now "$SYSTEMD_UNIT.timer" >/dev/null 2>&1 || true
    rm -f "$SYSTEMD_DIR/$SYSTEMD_UNIT.timer" "$SYSTEMD_DIR/$SYSTEMD_UNIT.service"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
  fi
}

install_cron() {
  write_autoupdate_runner
  mkdir -p "$DATA_DIR_ABS"
  if [ "$INTERVAL" -eq 1 ]; then
    cron_expr="* * * * *"
  elif [ "$INTERVAL" -lt 60 ]; then
    cron_expr="*/$INTERVAL * * * *"
  else
    hours=$((INTERVAL / 60))
    [ "$hours" -ge 1 ] || hours=1
    cron_expr="0 */$hours * * *"
  fi
  cron_line="$cron_expr /bin/sh $(shell_quote "$AUTOUPDATE_RUNNER") >> $(shell_quote "$AUTOUPDATE_LOG") 2>&1 $CRON_TAG"
  existing=$(crontab -l 2>/dev/null | grep -Fv "$CRON_TAG" || true)
  if [ -n "$existing" ]; then
    printf '%s\n%s\n' "$existing" "$cron_line" | crontab -
  else
    printf '%s\n' "$cron_line" | crontab -
  fi
  echo "Auto-update enabled via user crontab ($cron_expr)."
  echo "Logs: $AUTOUPDATE_LOG"
}

uninstall_cron() {
  if command -v crontab >/dev/null 2>&1; then
    existing=$(crontab -l 2>/dev/null || true)
    if printf '%s\n' "$existing" | grep -Fq "$CRON_TAG"; then
      filtered=$(printf '%s\n' "$existing" | grep -Fv "$CRON_TAG" || true)
      if [ -n "$filtered" ]; then
        printf '%s\n' "$filtered" | crontab -
      else
        crontab -r >/dev/null 2>&1 || true
      fi
    fi
  fi
}

auto_update_status() {
  chosen=$(detect_scheduler)
  cur_ver=$(read_current_version 2>/dev/null || echo "unknown")
  echo "Auto-update status ($AUTOUPDATE_SLUG)"
  echo "  Mode:            $MODE (data: $DATA_DIR_ABS)"
  echo "  Current version: $cur_ver"
  if [ -f "$FAILED_TAGS" ]; then
    held=$(awk '$2 >= 3 && !seen[$1]++ { printf "%s ", $1 }' "$FAILED_TAGS")
    if [ -n "$held" ]; then
      echo "  Held back:       ${held% } after three failed upgrades. Remove $FAILED_TAGS to retry."
    fi
  fi
  if [ -f "$AUTOUPDATE_RUNNER" ] && grep -q -- '--auto-sync-once' "$AUTOUPDATE_RUNNER"; then
    echo "  Repository sync: enabled (origin/main)"
  fi
  echo "  Detected host:   $OS_NAME (default scheduler: $chosen)"
  installed=0
  if [ -f "$LAUNCHD_PLIST" ]; then
    echo "  launchd:         installed ($LAUNCHD_PLIST)"
    installed=1
  fi
  if [ -f "$SYSTEMD_DIR/$SYSTEMD_UNIT.timer" ]; then
    active=$(systemctl --user is-active "$SYSTEMD_UNIT.timer" 2>/dev/null || echo "inactive")
    echo "  systemd timer:   installed ($SYSTEMD_UNIT.timer, state: $active)"
    installed=1
  fi
  if command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -Fq "$CRON_TAG"; then
    echo "  crontab:         installed ($CRON_TAG)"
    installed=1
  fi
  if [ "$installed" -eq 0 ]; then
    echo "  Schedule:        not installed"
  fi
  if [ -f "$AUTOUPDATE_LOG" ]; then
    echo "  Recent logs ($AUTOUPDATE_LOG):"
    tail -n 10 "$AUTOUPDATE_LOG" | sed 's/^/    /'
  fi
}

# Return 0 when release tag $1 is strictly newer than $2.
# Numeric components decide first; for the same base version a stable release
# outranks its own prereleases. Two prereleases of the same base are treated as
# not newer, so the updater holds a deliberately pinned prerelease instead of
# moving sideways or backwards.
release_tag_is_newer() {
  _rt_left=${1#v}
  _rt_right=${2#v}
  _rt_left_pre=""
  _rt_right_pre=""
  case $_rt_left in *-*) _rt_left_pre=${_rt_left#*-}; _rt_left=${_rt_left%%-*} ;; esac
  case $_rt_right in *-*) _rt_right_pre=${_rt_right#*-}; _rt_right=${_rt_right%%-*} ;; esac

  _rt_ifs=$IFS
  IFS=.
  set -- $_rt_left
  _rt_l1=${1:-0}; _rt_l2=${2:-0}; _rt_l3=${3:-0}
  set -- $_rt_right
  _rt_r1=${1:-0}; _rt_r2=${2:-0}; _rt_r3=${3:-0}
  IFS=$_rt_ifs

  for _rt_pair in "$_rt_l1 $_rt_r1" "$_rt_l2 $_rt_r2" "$_rt_l3 $_rt_r3"; do
    _rt_l=${_rt_pair%% *}
    _rt_r=${_rt_pair#* }
    case $_rt_l$_rt_r in *[!0-9]*) continue ;; esac
    if [ "$_rt_l" -gt "$_rt_r" ]; then return 0; fi
    if [ "$_rt_l" -lt "$_rt_r" ]; then return 1; fi
  done

  if [ -z "$_rt_left_pre" ] && [ -n "$_rt_right_pre" ]; then return 0; fi
  return 1
}

# One non-blocking lock covers repository sync and image upgrade. The same
# process may enter twice (sync, then upgrade). A live lock from another
# process means this tick should leave the checkout and the containers alone.
acquire_autoupdate_lock() {
  AUTOUPDATE_LOCK_PID=""
  mkdir -p "$DATA_DIR_ABS"
  if mkdir "$AUTOUPDATE_LOCK" 2>/dev/null; then
    printf '%s\n' "$$" > "$AUTOUPDATE_LOCK/pid"
    trap 'rm -rf "$AUTOUPDATE_LOCK"' EXIT INT TERM
    return 0
  fi
  AUTOUPDATE_LOCK_PID=$(cat "$AUTOUPDATE_LOCK/pid" 2>/dev/null || true)
  if [ -n "$AUTOUPDATE_LOCK_PID" ] && [ "$AUTOUPDATE_LOCK_PID" = "$$" ]; then
    return 0
  fi
  if [ -z "$AUTOUPDATE_LOCK_PID" ] || ! kill -0 "$AUTOUPDATE_LOCK_PID" 2>/dev/null; then
    rm -rf "$AUTOUPDATE_LOCK"
    mkdir "$AUTOUPDATE_LOCK" 2>/dev/null || return 1
    printf '%s\n' "$$" > "$AUTOUPDATE_LOCK/pid"
    trap 'rm -rf "$AUTOUPDATE_LOCK"' EXIT INT TERM
    return 0
  fi
  return 1
}

auto_update_once() {
  if ! acquire_autoupdate_lock; then
    autoupdate_log "Another auto-update run (pid=${AUTOUPDATE_LOCK_PID:-unknown}) is already in progress; skipping."
    exit 0
  fi

  latest_tag=$(fetch_latest_release_tag || true)
  if [ -z "$latest_tag" ]; then
    autoupdate_log "Failed to query latest GitHub release for $RELEASE_REPO; will retry next cycle."
    exit 0
  fi

  current_tag=$(read_current_version 2>/dev/null || true)
  if [ "$current_tag" = "$latest_tag" ]; then
    autoupdate_log "Up to date ($latest_tag)."
    exit 0
  fi
  # The latest release is not always ahead of what is running: a pinned
  # prerelease, or a manual --upgrade to a newer tag, both leave the deployment
  # ahead of releases/latest. Never move backwards on a plain "different tag".
  if [ -n "$current_tag" ] && ! release_tag_is_newer "$latest_tag" "$current_tag"; then
    autoupdate_log "Holding at $current_tag; latest release $latest_tag is not newer."
    exit 0
  fi

  failures=$(awk -v tag="$latest_tag" '$1 == tag { count=$2 } END { print count+0 }' "$FAILED_TAGS" 2>/dev/null || true)
  if [ "${failures:-0}" -ge 3 ]; then
    autoupdate_log "Skipping $latest_tag after three failed upgrades."
    exit 0
  fi
  AUTO_TAG="$latest_tag"
  AUTO_FAILURES="${failures:-0}"
  autoupdate_log "New release detected: ${current_tag:-unknown} -> $latest_tag. Upgrading ($MODE)..."
  UPGRADE=1
  VERSION="$latest_tag"
  DELTARAG_IMAGE="ghcr.io/deltarag-studio/deltarag:$VERSION"
  BUILD=0
  export DELTARAG_IMAGE
  ACTION="up"
}

auto_sync_once() {
  sync_root="$SYNC_ROOT"
  if ! git -C "$sync_root" rev-parse --git-dir >/dev/null 2>&1; then
    autoupdate_log "Repository sync skipped: $sync_root is not a git checkout."
    return 0
  fi
  sync_branch=$(git -C "$sync_root" rev-parse --abbrev-ref HEAD 2>/dev/null || echo HEAD)
  if [ "$sync_branch" = HEAD ]; then
    autoupdate_log "Repository sync skipped: detached HEAD in $sync_root."
    return 0
  fi
  if ! acquire_autoupdate_lock; then
    autoupdate_log "Repository sync skipped: another deployment task (pid=${AUTOUPDATE_LOCK_PID:-unknown}) is already running."
    return 0
  fi
  sync_dirty=$(git -C "$sync_root" status --porcelain 2>/dev/null || true)
  if [ -n "$sync_dirty" ]; then
    autoupdate_log "Repository sync skipped: $sync_root has uncommitted changes."
    return 0
  fi
  if ! git -C "$sync_root" remote get-url origin >/dev/null 2>&1; then
    autoupdate_log "Repository sync skipped: no origin remote in $sync_root."
    return 0
  fi
  # BatchMode and a closed prompt keep a missing credential from stalling the scheduler.
  if ! GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes" git -C "$sync_root" fetch --quiet origin main; then
    autoupdate_log "Repository sync skipped: could not fetch origin/main."
    return 0
  fi
  if git -C "$sync_root" merge-base --is-ancestor origin/main HEAD; then
    autoupdate_log "Repository already includes origin/main ($sync_branch)."
    return 0
  fi
  if git -C "$sync_root" -c merge.ff=true merge --ff-only origin/main >/dev/null 2>&1; then
    autoupdate_log "Fast-forwarded $sync_branch to origin/main."
    return 0
  fi
  if git -C "$sync_root" -c merge.ff=true -c user.name='DeltaRAG sync' -c user.email='sync@deltarag.local' merge --no-edit origin/main >/dev/null 2>&1; then
    autoupdate_log "Merged origin/main into $sync_branch."
    return 0
  fi
  git -C "$sync_root" merge --abort >/dev/null 2>&1 || true
  autoupdate_log "Repository sync left $sync_branch unchanged: merge with origin/main conflicted."
  return 0
}

# --- Handle planning & auto-update management actions before Docker checks ---

if [ "$WIZARD" -eq 1 ]; then
  deployment_wizard
  exit 0
fi

if [ "$PLAN" -eq 1 ]; then
  case "$ACTION" in
    auto-update-enable|auto-sync-enable)
      chosen=$(detect_scheduler)
      printf 'action=%s\nmode=%s\ndata=%s\ninterval=%sm\nscheduler=%s\ntarget=%s\ncommand=%s\n' \
        "${ACTION%-enable}" "$MODE" "$DATA_DIR_ABS" "$INTERVAL" "$chosen" "$(scheduler_target_path "$chosen")" "$(build_tick_command)"
      ;;
    auto-sync-once)
      printf 'action=auto-sync-once\nmode=%s\ndata=%s\nroot=%s\n' "$MODE" "$DATA_DIR_ABS" "$SYNC_ROOT"
      ;;
    auto-update-once)
      printf 'action=auto-update-once\nmode=%s\ndata=%s\nrepo=%s\n' "$MODE" "$DATA_DIR_ABS" "$RELEASE_REPO"
      ;;
    *)
      printf 'action=%s\nmode=%s\ndata=%s\nservices=app%s\nimage=%s\nproxy=%s\ndomain=%s\n' \
        "$ACTION" "$MODE" "$DATA_DIR" "$SERVICES" "${DELTARAG_IMAGE:-local build}" "$PROXY" "$DOMAIN"
      printf 'build_target=%s\n' "$DELTARAG_BUILD_TARGET"
      if [ "$USE_DOCLING" -eq 1 ]; then
        printf 'docling_image=%s\n' "$DOCLING_SERVE_IMAGE"
      else
        printf 'docling_image=\n'
      fi
      ;;
  esac
  exit 0
fi

case "$ACTION" in
  auto-update-status)
    auto_update_status
    exit 0
    ;;
  auto-update-disable)
    uninstall_launchd
    uninstall_systemd
    uninstall_cron
    rm -f "$AUTOUPDATE_RUNNER"
    echo "Background schedule disabled and removed for $AUTOUPDATE_SLUG."
    exit 0
    ;;
  auto-sync-once)
    auto_sync_once
    exit 0
    ;;
  auto-sync-enable|auto-update-enable)
    chosen=$(detect_scheduler)
    if [ "$chosen" = "windows-powershell" ]; then
      echo "On Windows, install native Task Scheduler auto-update via PowerShell:" >&2
      echo "  .\\scripts\\deploy.ps1 -AutoUpdate -IntervalMinutes $INTERVAL" >&2
      exit 1
    fi
    if [ "$chosen" = "unsupported" ]; then
      echo "No supported background scheduler found (launchd, systemd --user, or crontab)." >&2
      echo "You can schedule the single check command manually: $(build_tick_command)" >&2
      exit 1
    fi
    confirm_background_install "$chosen"
    case "$chosen" in
      launchd) install_launchd ;;
      systemd) install_systemd ;;
      cron) install_cron ;;
    esac
    exit 0
    ;;
  auto-update-once)
    if [ "$AUTO_SYNC" -eq 1 ]; then
      auto_sync_once
    fi
    auto_update_once
    ;;
esac

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker with the Compose v2 plugin is required." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Cannot reach the Docker daemon." >&2
  exit 1
fi

compose() {
  # Build a POSIX argument vector by prepending options without eval.
  if [ -n "$PROXY" ]; then set -- -f docker-compose.proxy.yml --profile "$PROXY" "$@"; fi
  if [ "$COMPOSE_FILE" = docker-compose.lite.yml ] && [ "$OLLAMA" -eq 1 ]; then
    set -- -f docker-compose.ollama.yml --profile ollama "$@"
  fi
  case "$MODE" in
    transition)
      set -- -p "${COMPOSE_PROJECT_NAME:-deltarag-lite}" -f "$COMPOSE_FILE" -f docker-compose.transition.yml \
        --profile enterprise --profile vllm --profile ollama "$@"
      ;;
    full) set -- -f "$COMPOSE_FILE" --profile enterprise --profile vllm --profile ollama "$@" ;;
    *) set -- -f "$COMPOSE_FILE" "$@" ;;
  esac
  if [ -f "$DEPLOY_ENV" ]; then set -- --env-file "$DEPLOY_ENV" "$@"; fi
  if [ -f .env ]; then set -- --env-file .env "$@"; fi
  docker compose "$@"
}

start_backing_services() {
  if [ -n "$BACKING_SERVICES" ]; then
    # Each name comes from the fixed component map above.
    # shellcheck disable=SC2086
    compose up -d --no-deps --wait --wait-timeout 180 $BACKING_SERVICES
  fi
}

start_stack() {
  start_backing_services || return 1
  verify_public_postgres || return 1
  compose up -d --no-deps "$@" --wait --wait-timeout 180 app || return 1
  if [ -n "$PROXY" ]; then
    compose up -d --no-deps --wait --wait-timeout 180 "$PROXY" || return 1
  fi
}

transition_start() {
  if [ "$TRANSITION" -eq 1 ] && [ ! -s "$STATE" ]; then
    if [ ! -s "$DATA_DIR/deltarag.db" ]; then
      echo "No Lite database found in $DATA_DIR." >&2
      return 1
    fi
    if [ "$BUILD" -eq 1 ]; then compose build app || return 1; fi
    start_backing_services || return 1
    verify_public_postgres || return 1
    printf '%s\n' "$COMPONENTS" > "$PENDING" || return 1
    compose stop app || return 1
    if ! compose run --rm --no-deps -T --entrypoint python -v "$REPO_ROOT/scripts/migrate_lite.py:/app/migrate_lite.py:ro" app /app/migrate_lite.py; then
      echo "Migration did not finish. Lite is stopped. Resume this command after correcting the error." >&2
      return 1
    fi
    start_stack --no-build || return 1
    mv "$PENDING" "$STATE"
  else
    start_stack "$@"
  fi
}

upgrade_stack() {
  local_container=$(compose ps -a -q app) || return 1
  previous_image=""
  if [ -n "$local_container" ]; then
    previous_image=$(docker inspect --format '{{.Image}}' "$local_container") || return 1
  elif [ -s "$IMAGE_STATE" ]; then
    previous_image=$(cat "$IMAGE_STATE")
  elif [ -s "$VERSION_STATE" ]; then
    previous_image="ghcr.io/deltarag-studio/deltarag:$(cat "$VERSION_STATE")"
  fi
  if [ -n "$local_container" ] || [ -s "$DATA_DIR_ABS/deltarag.db" ] ||
     { uses_postgres && [ -n "$(compose ps -a -q paradedb)" ]; }; then
    if uses_postgres; then compose up -d --no-deps --wait paradedb || return 1; fi
    DELTARAG_IMAGE="$previous_image" create_backup || return 1
  fi
  docker pull "$DELTARAG_IMAGE" || return 1
  if [ "$USE_DOCLING" -eq 1 ]; then
    docker pull "$DOCLING_SERVE_IMAGE" || return 1
  fi
  if ! transition_start --no-build; then
    echo "Upgrade failed while waiting for the new deployment." >&2
    if [ -n "$previous_image" ]; then
      echo "Restarting the previous image ($previous_image) with deployment records preserved." >&2
      DELTARAG_IMAGE="$previous_image" compose up -d --no-deps --no-build --pull never --wait --wait-timeout 180 app ||
        echo "Rollback failed. The pre-upgrade backup is in $DATA_DIR_ABS/backups." >&2
    fi
    return 1
  fi
  recorded_image="$DELTARAG_IMAGE"
  if [ "$VERSION" = latest ]; then
    new_container=$(compose ps -q app || true)
    if [ -n "$new_container" ]; then
      recorded_image=$(docker inspect --format '{{.Image}}' "$new_container") || recorded_image="$DELTARAG_IMAGE"
    fi
  fi
  printf '%s\n' "$recorded_image" > "$IMAGE_STATE.tmp"
  mv "$IMAGE_STATE.tmp" "$IMAGE_STATE"
  record_deployed_version "$VERSION"
}

if ! is_loopback "${DELTARAG_INTERNAL_BIND_HOST:-127.0.0.1}"; then
  echo "DELTARAG_INTERNAL_BIND_HOST must keep backing services on loopback." >&2
  exit 1
fi
DELTARAG_INTERNAL_BIND_HOST="${DELTARAG_INTERNAL_BIND_HOST:-127.0.0.1}"
case "$DELTARAG_INTERNAL_BIND_HOST" in
  localhost) DELTARAG_INTERNAL_BIND_HOST=127.0.0.1 ;;
  ::1) DELTARAG_INTERNAL_BIND_HOST="[::1]" ;;
esac
export DELTARAG_INTERNAL_BIND_HOST

prepare_start_environment() {
  if ! is_loopback "$BIND_HOST" || [ -n "$DOMAIN" ] || ! is_loopback "${DELTARAG_PROXY_BIND_HOST:-127.0.0.1}"; then
    PUBLIC_DEPLOYMENT=1
    generate_public_secrets
    for secret_key in POSTGRES_PASSWORD RUSTFS_ACCESS_KEY RUSTFS_SECRET_KEY REDIS_PASSWORD DELTARAG_BOOTSTRAP_TOKEN; do
      eval 'secret_value=${'"$secret_key"'-}'
      if [ -z "$secret_value" ]; then unset "$secret_key"; fi
    done
  fi
}

case "$ACTION" in
  stop)
    compose down
    echo "Stopped. Data in $DATA_DIR is preserved."
    ;;
  uninstall)
    had_runner=0
    if [ -f "$AUTOUPDATE_RUNNER" ]; then had_runner=1; fi
    remove_deployment
    if [ "$had_runner" -eq 1 ]; then
      uninstall_launchd
      uninstall_systemd
      uninstall_cron
      rm -f "$AUTOUPDATE_RUNNER"
    fi
    ;;
  status)
    compose ps
    ;;
  logs)
    if [ "$FOLLOW" -eq 1 ]; then compose logs -f --tail=120; else compose logs --tail=120; fi
    ;;
  backup)
    if uses_postgres; then compose up -d --no-deps --wait paradedb; fi
    create_backup
    ;;
  restore)
    mkdir -p "$DATA_DIR_ABS"
    prepare_start_environment
    preflight_start
    restore_backup
    ;;
  up)
    mkdir -p "$DATA_DIR_ABS"
    if [ "$PROFILE" = vllm ] && [ -n "$AUTO_TAG" ]; then check_vllm; fi
    prepare_start_environment
    preflight_start
    if [ "$UPGRADE" -eq 1 ]; then
      if ! upgrade_stack; then
        if [ -n "$AUTO_TAG" ]; then
          printf '%s %s\n' "$AUTO_TAG" "$((AUTO_FAILURES + 1))" >> "$FAILED_TAGS"
          autoupdate_log "Upgrade to $AUTO_TAG failed (attempt $((AUTO_FAILURES + 1))/3)."
        fi
        exit 1
      fi
      if [ -n "$AUTO_TAG" ]; then autoupdate_log "Upgraded to $AUTO_TAG."; fi
    else
      BUILD_FLAG="--no-build"
      if [ "$BUILD" -eq 1 ]; then BUILD_FLAG="--build"; fi
      transition_start "$BUILD_FLAG"
    fi
    if [ "$ORIG_MODE" = full ] && [ -n "$COMPONENTS" ]; then
      printf '%s\n' "$COMPONENTS" > "$STATE"
    fi
    if [ "$PROXY" = caddy ]; then
      echo "DeltaRAG is ready. Open https://${DOMAIN:-localhost}."
    elif [ "$PROXY" = nginx ]; then
      echo "DeltaRAG is ready behind Nginx on port ${DELTARAG_HTTP_PORT:-80}."
    else
      echo "DeltaRAG is ready on port $PORT. Open http://localhost:$PORT"
    fi
    echo "Mode: $MODE · data: $DATA_DIR"
    if [ "$MODE" = demo ]; then
      echo "Online Demo Mode enabled (zero-cost mock models, preloaded multi-version libraries, 1-click viewer entry)."
      echo "Capture a clean snapshot for scheduled resets with: DELTARAG_APP_PORT=$PORT ./scripts/demo_reset.sh --snapshot"
    elif [ "$MODE" = demo-full ]; then
      echo "Online Demo Mode enabled on the Full stack (production on PostgreSQL/Qdrant/RustFS/Redis, sandbox on SQLite + Mock)."
      echo "Reset only the sandbox with: DELTARAG_DEMO_COMPOSE=$REPO_ROOT/docker-compose.demo-full.yml DELTARAG_DEMO_SANDBOX_DIR=$DATA_DIR_ABS/demo-sandbox ./scripts/demo_reset.sh --reset"
    elif [ -s "$DEPLOY_ENV" ]; then
      echo "For first-run registration, find DELTARAG_BOOTSTRAP_TOKEN in $DEPLOY_ENV."
    elif [ -s "$DATA_DIR/.bootstrap-token" ]; then
      echo "For first-run registration, find the bootstrap token in $DATA_DIR/.bootstrap-token."
    fi
    ;;
esac
