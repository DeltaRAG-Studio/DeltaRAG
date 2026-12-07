#!/usr/bin/env sh
# DeltaRAG one-command launcher for macOS, Linux and Windows (Git Bash / WSL).
#
#   curl -fsSL .../deploy.sh | sh          # not supported: the repo must be checked out
#   ./scripts/deploy.sh                     # lightweight: API + Studio only, SQLite
#   ./scripts/deploy.sh --demo              # online demo sandbox: Lite + Mock, zero API cost
#   ./scripts/deploy.sh --demo --proxy nginx
#   ./scripts/deploy.sh --full              # enterprise stack: PostgreSQL, Qdrant, RustFS, Redis
#   ./scripts/deploy.sh --upgrade           # upgrade in place to latest GHCR image
#   ./scripts/deploy.sh --upgrade --version latest
#   ./scripts/deploy.sh --auto-update       # poll GitHub Releases every 5 min and auto-upgrade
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
PROXY=""
DEMO_DOMAIN_ARG="${DEMO_DOMAIN:-}"
UPGRADE=0
VERSION="latest"
TRANSITION=0
COMPONENTS=""
PLAN=0
INTERVAL=5
SCHEDULER="auto"
ASSUME_YES=0
RELEASE_REPO="${DELTARAG_RELEASE_REPO:-DeltaRAG-Studio/DeltaRAG}"
RELEASE_API_URL="${DELTARAG_RELEASE_API_URL:-}"

usage() {
  cat <<'EOF'
DeltaRAG launcher (works across Lite, Demo, Full, and Lite-to-Full deployments)

  --lite                 only DeltaRAG itself: API + Studio, SQLite, local blobs (default)
  --demo                 online demo sandbox: Lite + Mock models, preloaded KBs, zero API cost
  --proxy <name>         with --demo, also start a rate-limiting reverse proxy: caddy | nginx
  --domain <host>        with --demo --proxy caddy, set DEMO_DOMAIN for automatic HTTPS
  --full                 enterprise stack: PostgreSQL/ParadeDB + Qdrant + RustFS + Redis
  --vllm                 with --full, also start the local vLLM GPU profile
  --upgrade              pull a published GHCR image and recreate the app in place (default: latest)
  --latest               shorthand for --upgrade --version latest
  --version <tag>        target for --upgrade: latest or vX.Y.Z (default: latest)
  --lite-to-full         preserve Lite data and add selected Full services
  --components <csv>     with --lite-to-full: postgres,qdrant,rustfs,redis,vllm,ollama
  --auto-update          install persistent background auto-update (polls GitHub Releases every 5 min)
  --auto-update-disable  stop and remove the background auto-update schedule for this deployment
  --auto-update-status   show auto-update scheduler status, current version, and recent log lines
  --auto-update-once     run a single release check and upgrade if a newer GitHub Release exists
  --interval <minutes>   polling interval for --auto-update (default: 5)
  --scheduler <kind>     scheduler backend for --auto-update: auto | systemd | launchd | cron
  -y, --yes              skip interactive confirmation when installing --auto-update
  --plan                 print the resulting deployment or auto-update plan without changing it
  --port <port>          host port for Studio/API (default 8080, or $DELTARAG_APP_PORT)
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
    --proxy) shift; PROXY="${1:?--proxy needs caddy or nginx}" ;;
    --domain) shift; DEMO_DOMAIN_ARG="${1:?--domain needs a hostname}" ;;
    --full) MODE="full" ;;
    --vllm) PROFILE="vllm" ;;
    --upgrade) UPGRADE=1 ;;
    --latest) UPGRADE=1; VERSION="latest" ;;
    --version) shift; VERSION="${1:?--version needs a tag}"; UPGRADE=1 ;;
    --lite-to-full) TRANSITION=1 ;;
    --components) shift; COMPONENTS="${1:?--components needs a list}" ;;
    --auto-update) ACTION="auto-update-enable" ;;
    --auto-update-disable) ACTION="auto-update-disable" ;;
    --auto-update-status) ACTION="auto-update-status" ;;
    --auto-update-once) ACTION="auto-update-once" ;;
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
if [ -n "$PROXY" ]; then
  if [ "$MODE" != "demo" ]; then
    echo "--proxy requires --demo." >&2
    exit 2
  fi
  case "$PROXY" in
    caddy|nginx) ;;
    *) echo "--proxy must be 'caddy' or 'nginx'." >&2; exit 2 ;;
  esac
fi
if [ -n "$DEMO_DOMAIN_ARG" ] && [ "$MODE" != "demo" ] && [ "${DEMO_DOMAIN:-}" != "$DEMO_DOMAIN_ARG" ]; then
  echo "--domain requires --demo." >&2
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
AUTOUPDATE_LOG="$DATA_DIR_ABS/autoupdate.log"
AUTOUPDATE_LOCK="$DATA_DIR_ABS/.autoupdate.lock"
AUTOUPDATE_RUNNER="$DATA_DIR_ABS/.autoupdate-runner.sh"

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
  SERVICES=" paradedb qdrant rustfs redis"
  # Keep the configured backends on upgrades. Storage migration is explicit.
  if [ "$PROFILE" = "vllm" ]; then SERVICES="$SERVICES vllm-embedding vllm-reranker vllm-llm"; fi
elif [ "$MODE" = "demo" ]; then
  if [ -n "$PROFILE" ]; then
    echo "--vllm cannot be combined with --demo (demo mode uses zero-cost mock models)." >&2
    exit 2
  fi
  if [ -n "$PROXY" ]; then
    PROFILE="$PROXY"
    SERVICES=" $PROXY"
  fi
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
if [ "$MODE" = "demo" ]; then
  export DELTARAG_DEMO_DATA_DIR="$DATA_DIR"
  if [ -n "$DEMO_DOMAIN_ARG" ]; then
    export DEMO_DOMAIN="$DEMO_DOMAIN_ARG"
    case "$DEMO_DOMAIN_ARG" in
      :*|localhost|localhost:*|127.0.0.1|127.0.0.1:*|http://*) ;;
      *) export DELTARAG_COOKIE_SECURE="${DELTARAG_COOKIE_SECURE:-true}" ;;
    esac
  fi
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
  if [ "$ORIG_MODE" = "full" ] && [ "$PROFILE" = "vllm" ]; then
    cmd="$cmd --vllm"
  fi
  if [ "$ORIG_MODE" = "demo" ] && [ -n "$PROXY" ]; then
    cmd="$cmd --proxy $(shell_quote "$PROXY")"
  fi
  if [ "$ORIG_MODE" = "demo" ] && [ -n "$DEMO_DOMAIN_ARG" ]; then
    cmd="$cmd --domain $(shell_quote "$DEMO_DOMAIN_ARG")"
  fi
  cmd="$cmd --port $(shell_quote "$PORT") --bind $(shell_quote "$BIND_HOST") --data-dir $(shell_quote "$DATA_DIR_ABS") --auto-update-once"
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
    target_tag=$(read_current_version 2>/dev/null || fetch_latest_release_tag 2>/dev/null || true)
  fi
  if is_valid_release_tag "$target_tag"; then
    mkdir -p "$DATA_DIR"
    printf '%s\n' "$target_tag" > "$VERSION_STATE.tmp"
    mv "$VERSION_STATE.tmp" "$VERSION_STATE"
  fi
}

confirm_background_install() {
  chosen="$1"
  target=$(scheduler_target_path "$chosen")
  tick_cmd=$(build_tick_command)
  cat <<EOF
DeltaRAG Auto-Update Setup
  Mode:       $MODE (data: $DATA_DIR_ABS)
  Scheduler:  $chosen ($target)
  Schedule:   every $INTERVAL minute(s), persists across reboots/login
  Source:     ${RELEASE_API_URL:-https://github.com/$RELEASE_REPO/releases/latest}
  Command:    $tick_cmd
  Log file:   $AUTOUPDATE_LOG

This will register a recurring background task on your host that automatically
pulls new DeltaRAG GitHub Releases and restarts the app container when updates appear.
EOF
  if [ "$ASSUME_YES" -eq 1 ]; then
    return 0
  fi
  if [ ! -t 0 ]; then
    echo "Refusing to register a background task without interactive confirmation. Re-run in a terminal or pass --yes." >&2
    exit 2
  fi
  printf 'Allow DeltaRAG to install this background auto-update task? [y/N]: '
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

auto_update_once() {
  mkdir -p "$DATA_DIR_ABS"
  # Acquire non-blocking atomic lock with stale-PID recovery
  if ! mkdir "$AUTOUPDATE_LOCK" 2>/dev/null; then
    if [ -f "$AUTOUPDATE_LOCK/pid" ]; then
      lock_pid=$(cat "$AUTOUPDATE_LOCK/pid" 2>/dev/null || true)
      if [ -n "$lock_pid" ] && ! kill -0 "$lock_pid" 2>/dev/null; then
        rm -rf "$AUTOUPDATE_LOCK"
        mkdir "$AUTOUPDATE_LOCK" 2>/dev/null || exit 0
      else
        autoupdate_log "Another auto-update run (pid=${lock_pid:-unknown}) is already in progress; skipping."
        exit 0
      fi
    else
      exit 0
    fi
  fi
  printf '%s\n' "$$" > "$AUTOUPDATE_LOCK/pid"
  trap 'rm -rf "$AUTOUPDATE_LOCK"' EXIT INT TERM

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

  autoupdate_log "New release detected: ${current_tag:-unknown} -> $latest_tag. Upgrading ($MODE)..."
  UPGRADE=1
  VERSION="$latest_tag"
  DELTARAG_IMAGE="ghcr.io/deltarag-studio/deltarag:$VERSION"
  BUILD=0
  export DELTARAG_IMAGE
  ACTION="up"
}

# --- Handle planning & auto-update management actions before Docker checks ---

if [ "$PLAN" -eq 1 ]; then
  case "$ACTION" in
    auto-update-enable)
      chosen=$(detect_scheduler)
      printf 'action=auto-update\nmode=%s\ndata=%s\ninterval=%sm\nscheduler=%s\ntarget=%s\ncommand=%s\n' \
        "$MODE" "$DATA_DIR_ABS" "$INTERVAL" "$chosen" "$(scheduler_target_path "$chosen")" "$(build_tick_command)"
      ;;
    auto-update-once)
      printf 'action=auto-update-once\nmode=%s\ndata=%s\nrepo=%s\n' "$MODE" "$DATA_DIR_ABS" "$RELEASE_REPO"
      ;;
    *)
      printf 'mode=%s\ndata=%s\nservices=app%s\nimage=%s\n' "$MODE" "$DATA_DIR" "$SERVICES" "${DELTARAG_IMAGE:-local build}"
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
    echo "Auto-update disabled and removed for $AUTOUPDATE_SLUG."
    exit 0
    ;;
  auto-update-enable)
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
  if [ "$MODE" = "transition" ]; then
    docker compose -p "${COMPOSE_PROJECT_NAME:-deltarag-lite}" -f "$COMPOSE_FILE" -f docker-compose.transition.yml --profile enterprise --profile vllm --profile ollama "$@"
  elif [ "$MODE" = "full" ]; then
    docker compose -f "$COMPOSE_FILE" --profile enterprise ${PROFILE:+--profile "$PROFILE"} "$@"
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
    if ! compose run --rm --no-deps --entrypoint python -v "$REPO_ROOT/scripts/migrate_lite.py:/app/migrate_lite.py:ro" app /app/migrate_lite.py; then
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
      record_deployed_version "$VERSION"
    fi
    echo "DeltaRAG is ready on port $PORT. Open http://localhost:$PORT"
    echo "Mode: $MODE · data: $DATA_DIR"
    if [ "$MODE" = "demo" ]; then
      echo "Online Demo Mode enabled (zero-cost mock models, preloaded multi-version libraries, 1-click viewer entry)."
      echo "Capture a clean snapshot for scheduled resets with: ./scripts/demo_reset.sh --snapshot"
    elif [ -s "$DATA_DIR/.bootstrap-token" ]; then
      echo "For first-run registration, find the bootstrap token in $DATA_DIR/.bootstrap-token."
    fi
    ;;
esac
