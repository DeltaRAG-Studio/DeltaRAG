#!/usr/bin/env sh
# POSIX shell helpers sourced by deploy.sh.

is_loopback() {
  case "$1" in
    127.0.0.1|localhost|::1|'[::1]') return 0 ;;
    *) return 1 ;;
  esac
}

check_vllm() {
  platform=$(uname -s 2>/dev/null || true)
  machine=$(uname -m 2>/dev/null || true)
  if [ "$platform" = Darwin ] || [ "$machine" = arm64 ] || [ "$machine" = aarch64 ] ||
     ! command -v nvidia-smi >/dev/null 2>&1; then
    echo "vLLM requires a supported NVIDIA GPU host. Use --ollama on this host." >&2
    return 1
  fi
}

read_deploy_env() {
  [ -f "$1" ] || return 0
  awk -v key="$2" '
    /^[[:space:]]*#/ { next }
    {
      line=$0; sub(/^[[:space:]]*(export[[:space:]]+)?/, "", line)
      if (line ~ ("^" key "[[:space:]]*=")) {
        sub(/^[^=]*=[[:space:]]*/, "", line)
        sub(/[[:space:]]+#[^\r]*$/, "", line)
        sub(/[[:space:]\r]+$/, "", line)
        if (line ~ /^".*"$/ || (substr(line,1,1) == "\047" && substr(line,length(line),1) == "\047")) {
          line=substr(line,2,length(line)-2)
        }
        value=line
      }
    }
    END { if (value != "") print value }
  ' "$1"
}

generate_public_secrets() (
  set -eu
  umask 077
  scratch=$(mktemp "$DATA_DIR_ABS/.env.deploy.XXXXXX")
  trap 'rm -f "$scratch"' EXIT
  if [ -f "$DEPLOY_ENV" ]; then cat "$DEPLOY_ENV" > "$scratch"; fi
  changed=0
  for key in POSTGRES_PASSWORD RUSTFS_ACCESS_KEY RUSTFS_SECRET_KEY REDIS_PASSWORD DELTARAG_BOOTSTRAP_TOKEN; do
    # Only these fixed variable names are expanded. Never source a dotenv file.
    provided=""
    eval 'provided=${'"$key"'-}'
    persisted=$(read_deploy_env "$DEPLOY_ENV" "$key")
    case "$provided" in
      deltarag|deltaragsecret)
        echo "Set a strong $key in the environment before starting a public deployment." >&2
        exit 1
        ;;
      "") ;;
      *) continue ;;
    esac
    case "$persisted" in
      ""|deltarag|deltaragsecret)
        if command -v openssl >/dev/null 2>&1; then
          generated=$(openssl rand -hex 24)
        else
          generated=$(od -An -N24 -tx1 /dev/urandom | tr -d '[:space:]')
        fi
        if ! printf '%s\n' "$generated" | grep -Eq '^[a-f0-9]{48}$'; then
          echo "Could not generate a strong value for $key." >&2
          exit 1
        fi
        printf '\n%s=%s\n' "$key" "$generated" >> "$scratch"
        changed=1
        ;;
    esac
  done
  if [ "$changed" -eq 1 ] || [ ! -f "$DEPLOY_ENV" ]; then
    mv -f "$scratch" "$DEPLOY_ENV"
  fi
  chmod 600 "$DEPLOY_ENV"
)

preflight_start() {
  if [ -z "$(compose ps -a -q app)" ]; then
    ports_to_check=$PORT
    if [ -n "$PROXY" ]; then
      ports_to_check=${DELTARAG_HTTP_PORT:-80}
      if [ "$PROXY" = caddy ]; then ports_to_check="$ports_to_check ${DELTARAG_HTTPS_PORT:-443}"; fi
    fi
    for check_port in $ports_to_check; do
      if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$check_port" -sTCP:LISTEN -t >/dev/null 2>&1; then
        echo "TCP port $check_port is already in use. Choose an available port." >&2
        return 1
      elif command -v nc >/dev/null 2>&1 && nc -z -w 1 127.0.0.1 "$check_port" >/dev/null 2>&1; then
        echo "TCP port $check_port is already in use. Choose an available port." >&2
        return 1
      fi
    done
  fi
  free_kb=$(df -Pk "$DATA_DIR_ABS" | awk 'NR == 2 {print $4}')
  if [ -n "$free_kb" ] && [ "$free_kb" -lt 2097152 ]; then
    echo "Warning: less than 2 GB of free disk space for $DATA_DIR_ABS." >&2
  fi
}

uses_postgres() {
  # demo-full keeps the enterprise stack for production accounts, so its
  # backups must use pg_dump like a plain Full deployment. Treating it as
  # SQLite makes create_backup() look for a nonexistent deltarag.db and
  # aborts every auto-upgrade before the new image is even pulled.
  [ "$MODE" = full ] || [ "$MODE" = demo-full ] ||
    { [ "$MODE" = transition ] && [ -s "$STATE" ] && [ "$DELTARAG_TRANSITION_STORAGE" = postgres ]; }
}

verify_public_postgres() {
  if [ "$PUBLIC_DEPLOYMENT" -eq 0 ]; then return 0; fi
  case " $BACKING_SERVICES " in
    *" paradedb "*)
      # The PostgreSQL variables are read inside its container.
      # shellcheck disable=SC2016
      if ! compose exec -T paradedb sh -ec 'PGPASSWORD="$POSTGRES_PASSWORD" psql -w -qAt -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT 1" >/dev/null'; then
        echo "PostgreSQL rejected the configured password. Rotate the existing volume credentials before public deployment." >&2
        return 1
      fi
      ;;
  esac
}

sqlite_backup() {
  source_db=$1
  dest_db=$2
  if command -v python3 >/dev/null 2>&1; then
    python3 "$REPO_ROOT/scripts/deploy_sqlite.py" "$source_db" "$dest_db"
  elif command -v sqlite3 >/dev/null 2>&1; then
    # The sqlite3 shell understands double-quoted dot-command paths.
    quoted_dest=$(printf '%s' "$dest_db" | sed 's/[\\"]/\\\\&/g')
    sqlite3 -readonly "$source_db" ".timeout 5000" ".backup \"$quoted_dest\""
  else
    compose run --rm --no-deps -T --entrypoint python \
      -v "$REPO_ROOT/scripts/deploy_sqlite.py:/app/deploy_sqlite.py:ro" \
      -v "$(dirname "$source_db"):/snapshot-src" \
      -v "$(dirname "$dest_db"):/snapshot-dst" \
      app /app/deploy_sqlite.py "/snapshot-src/${source_db##*/}" "/snapshot-dst/${dest_db##*/}"
  fi
}

create_backup() (
  set -eu
  umask 077
  mkdir -p "$DATA_DIR_ABS/backups" || exit 1
  stamp=$(date -u '+%Y%m%dT%H%M%SZ')
  pending_backup=$(mktemp -d "$DATA_DIR_ABS/backups/.$stamp.XXXXXX") || exit 1
  trap 'rm -rf "$pending_backup"' EXIT
  if uses_postgres; then
    # shellcheck disable=SC2016
    compose exec -T paradedb sh -ec 'exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$pending_backup/deltarag.dump" || exit 1
    [ -s "$pending_backup/deltarag.dump" ] || exit 1
  else
    sqlite_backup "$DATA_DIR_ABS/deltarag.db" "$pending_backup/deltarag.db" || exit 1
  fi
  if [ -d "$DATA_DIR_ABS/blobs" ]; then
    cp -Rp "$DATA_DIR_ABS/blobs" "$pending_backup/blobs" || exit 1
  fi
  case " $SERVICES " in
    *" rustfs "*)
      if [ -n "$(compose ps -q rustfs)" ]; then
        mkdir "$pending_backup/rustfs" || exit 1
        compose cp rustfs:/data/. "$pending_backup/rustfs" || exit 1
      fi
      ;;
  esac
  completed_backup=$(dirname "$pending_backup")/"${pending_backup##*/.}"
  mv "$pending_backup" "$completed_backup" || exit 1
  printf 'Backup saved to %s\n' "$completed_backup" >&2
)

restore_backup() {
  if [ ! -d "$RESTORE_PATH" ]; then
    echo "Backup directory does not exist: $RESTORE_PATH" >&2
    return 1
  fi
  if [ -d "$RESTORE_PATH/rustfs" ]; then
    case " $BACKING_SERVICES " in
      *" rustfs "*) ;;
      *) echo "This backup needs the rustfs component enabled." >&2; return 1 ;;
    esac
  fi
  if uses_postgres; then
    [ -s "$RESTORE_PATH/deltarag.dump" ] || { echo "The backup is missing deltarag.dump." >&2; return 1; }
    compose up -d --no-deps --wait paradedb
    create_backup
    compose stop app
    # shellcheck disable=SC2016
    if ! compose exec -T paradedb sh -ec \
      'exec pg_restore --clean --if-exists --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
      < "$RESTORE_PATH/deltarag.dump"; then
      compose start app
      return 1
    fi
  else
    [ -s "$RESTORE_PATH/deltarag.db" ] || { echo "The backup is missing deltarag.db." >&2; return 1; }
    if [ -s "$DATA_DIR_ABS/deltarag.db" ]; then create_backup; fi
    restored_db=$(mktemp "$DATA_DIR_ABS/.restore.XXXXXX")
    if ! sqlite_backup "$RESTORE_PATH/deltarag.db" "$restored_db"; then
      rm -f "$restored_db"
      return 1
    fi
    compose stop app
    rm -f "$DATA_DIR_ABS/deltarag.db-wal" "$DATA_DIR_ABS/deltarag.db-shm"
    mv -f "$restored_db" "$DATA_DIR_ABS/deltarag.db"
  fi
  # CAS files have content-addressed names, so copying missing files preserves unrelated objects.
  if [ -d "$RESTORE_PATH/blobs" ]; then
    mkdir -p "$DATA_DIR_ABS/blobs"
    cp -Rp "$RESTORE_PATH/blobs/." "$DATA_DIR_ABS/blobs/"
  fi
  if [ -d "$RESTORE_PATH/rustfs" ]; then
    compose up -d --no-deps rustfs
    compose stop rustfs
    compose cp "$RESTORE_PATH/rustfs/." rustfs:/data
  fi
  start_stack --no-build
  echo "Restored data from $RESTORE_PATH."
}

remove_deployment() {
  if [ "$PURGE_DATA" -eq 0 ]; then
    compose down --remove-orphans
    echo "Uninstalled. Data in $DATA_DIR_ABS and named Docker volumes are preserved."
    return
  fi
  canonical_data=$(CDPATH='' cd -- "$DATA_DIR_ABS" && pwd -P)
  case "$canonical_data" in
    /|"") echo "Cannot purge the filesystem root." >&2; return 1 ;;
  esac
  case "$REPO_ROOT/" in
    "$canonical_data/"*) echo "Cannot purge the project or one of its parent directories." >&2; return 1 ;;
  esac
  if [ "$canonical_data" = "${HOME:-}" ]; then
    echo "Cannot purge the home directory." >&2
    return 1
  fi
  if [ "$ASSUME_YES" -ne 1 ]; then
    printf 'This permanently deletes %s and the Compose volumes. Type purge to continue: ' "$canonical_data" >&2
    read -r answer
    [ "$answer" = purge ] || { echo "Uninstall cancelled."; return 1; }
  fi
  compose down --remove-orphans --volumes
  rm -rf "$canonical_data"
  echo "Uninstalled and deleted data and named volumes."
}
