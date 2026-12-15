#!/usr/bin/env bash
# Atomic snapshot & scheduled reset helper for DeltaRAG Online Demo Mode.
#
# Usage:
#   ./scripts/demo_reset.sh --snapshot   # Capture current clean seeded data as golden snapshot
#   ./scripts/demo_reset.sh --reset      # Restore golden snapshot (or wipe for clean re-seed) & restart app
#
# Example crontab (reset every 6 hours):
#   0 */6 * * * /opt/DeltaRAG/scripts/demo_reset.sh --reset >> /var/log/deltarag-demo-reset.log 2>&1

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${DELTARAG_DEMO_COMPOSE:-$ROOT_DIR/docker-compose.demo.yml}"
# An explicit sandbox directory is the demo-full reset target. It wins over
# DELTARAG_DEMO_DATA_DIR so a shell that already points at the plain demo
# database cannot wipe that database by mistake.
if [ -n "${DELTARAG_DEMO_SANDBOX_DIR:-}" ]; then
  DATA_DIR="$DELTARAG_DEMO_SANDBOX_DIR"
  SNAPSHOT_DIR="${DELTARAG_DEMO_SNAPSHOT_DIR:-${DATA_DIR}-snapshot}"
else
  DATA_DIR="${DELTARAG_DEMO_DATA_DIR:-$ROOT_DIR/data/demo}"
  SNAPSHOT_DIR="${DELTARAG_DEMO_SNAPSHOT_DIR:-$ROOT_DIR/data/demo-snapshot}"
fi
HEALTH_URL="${DELTARAG_DEMO_HEALTH_URL:-http://127.0.0.1:${DELTARAG_APP_PORT:-8080}/api/v1/system/health}"
MODE="${1:---reset}"

log() {
  printf '[%s] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"
}

wait_healthy() {
  local retries=30
  for ((i = 1; i <= retries; i++)); do
    if curl -fsS --max-time 3 "$HEALTH_URL" >/dev/null 2>&1; then
      log "Demo service is healthy ($HEALTH_URL)."
      return 0
    fi
    sleep 1
  done
  log "WARNING: Demo service did not report healthy within ${retries}s ($HEALTH_URL)."
  return 1
}

snapshot_demo() {
  log "Stopping app briefly to capture a consistent SQLite + CAS snapshot..."
  docker compose -f "$COMPOSE_FILE" stop app
  mkdir -p "$SNAPSHOT_DIR"
  rm -rf "$SNAPSHOT_DIR.tmp"
  mkdir -p "$SNAPSHOT_DIR.tmp"

  if [ ! -f "$DATA_DIR/deltarag.db" ]; then
    log "ERROR: $DATA_DIR/deltarag.db not found. Start the demo stack first so it seeds."
    docker compose -f "$COMPOSE_FILE" start app
    exit 1
  fi

  cp -a "$DATA_DIR/deltarag.db" "$SNAPSHOT_DIR.tmp/deltarag.db"
  if [ -d "$DATA_DIR/blobs" ]; then
    cp -a "$DATA_DIR/blobs" "$SNAPSHOT_DIR.tmp/blobs"
  else
    mkdir -p "$SNAPSHOT_DIR.tmp/blobs"
  fi
  if [ -f "$DATA_DIR/.master.key" ]; then
    cp -a "$DATA_DIR/.master.key" "$SNAPSHOT_DIR.tmp/.master.key"
  fi

  rm -rf "$SNAPSHOT_DIR"
  mv "$SNAPSHOT_DIR.tmp" "$SNAPSHOT_DIR"
  log "Golden snapshot saved to $SNAPSHOT_DIR."

  docker compose -f "$COMPOSE_FILE" start app
  wait_healthy
}

reset_demo() {
  log "Stopping demo app for atomic state reset..."
  docker compose -f "$COMPOSE_FILE" stop app

  mkdir -p "$DATA_DIR"
  rm -rf "$DATA_DIR/deltarag.db" "$DATA_DIR/deltarag.db-wal" "$DATA_DIR/deltarag.db-shm" "$DATA_DIR/blobs"

  if [ -f "$SNAPSHOT_DIR/deltarag.db" ]; then
    log "Restoring golden snapshot from $SNAPSHOT_DIR..."
    cp -a "$SNAPSHOT_DIR/deltarag.db" "$DATA_DIR/deltarag.db"
    if [ -d "$SNAPSHOT_DIR/blobs" ]; then
      cp -a "$SNAPSHOT_DIR/blobs" "$DATA_DIR/blobs"
    else
      mkdir -p "$DATA_DIR/blobs"
    fi
    if [ -f "$SNAPSHOT_DIR/.master.key" ]; then
      cp -a "$SNAPSHOT_DIR/.master.key" "$DATA_DIR/.master.key"
    fi
  else
    log "No golden snapshot found at $SNAPSHOT_DIR — app will re-seed cleanly on startup."
    mkdir -p "$DATA_DIR/blobs"
  fi

  log "Starting demo app..."
  docker compose -f "$COMPOSE_FILE" start app
  wait_healthy
}

case "$MODE" in
  --snapshot)
    snapshot_demo
    ;;
  --reset)
    reset_demo
    ;;
  --paths)
    printf 'data=%s\nsnapshot=%s\ncompose=%s\n' "$DATA_DIR" "$SNAPSHOT_DIR" "$COMPOSE_FILE"
    ;;
  *)
    echo "Usage: $0 [--snapshot|--reset]" >&2
    exit 2
    ;;
esac
