#!/usr/bin/env bash
# Restore a custom-format pg_dump archive (made by backup-db.sh) into a target database
# inside the running PostgreSQL container. Verifies SHA-256 sidecar when present.
#
# Usage:
#   bash infra/scripts/restore-db.sh <dump_file> [target_db_name]
#   bash infra/scripts/restore-db.sh dist/backups/portev.dump portev_restore_verify
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: bash infra/scripts/restore-db.sh <dump_file> [target_db_name]" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

DUMP_FILE="$1"
DB_USER="${PORTEV_DB_USER:-portev}"
TARGET_DB="${2:-${PORTEV_DB_NAME:-portev}}"

if [ ! -s "$DUMP_FILE" ]; then
  echo "[restore-db] error: dump file not found or empty: $DUMP_FILE" >&2
  exit 1
fi

if [ -f "${DUMP_FILE}.sha256" ]; then
  EXPECTED="$(awk '{print $1}' "${DUMP_FILE}.sha256")"
  ACTUAL="$(sha256sum "$DUMP_FILE" | awk '{print $1}')"
  if [ "$EXPECTED" != "$ACTUAL" ]; then
    echo "[restore-db] error: SHA-256 mismatch for $DUMP_FILE (expected $EXPECTED, got $ACTUAL)" >&2
    exit 1
  fi
  echo "[restore-db] checksum verified (${ACTUAL:0:16}...)"
fi

CID="$(compose ps -q db)"
if [ -z "$CID" ]; then
  echo "[restore-db] error: db container is not running under ${PORTEV_COMPOSE_FILE:-infra/compose.yaml}" >&2
  exit 1
fi

TMP_IN_CONTAINER="/tmp/portev-restore-$$.dump"
cleanup() {
  MSYS_NO_PATHCONV=1 compose exec -T db rm -f "$TMP_IN_CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT

MSYS_NO_PATHCONV=1 compose exec -T db sh -c "cat > '${TMP_IN_CONTAINER}'" < "$DUMP_FILE"

echo "[restore-db] recreating clean database '${TARGET_DB}' with btree_gist..."
compose exec -T db psql -U "$DB_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${TARGET_DB}' AND pid <> pg_backend_pid();" >/dev/null
compose exec -T db psql -U "$DB_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "DROP DATABASE IF EXISTS \"${TARGET_DB}\";"
compose exec -T db psql -U "$DB_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "CREATE DATABASE \"${TARGET_DB}\";"
compose exec -T db psql -U "$DB_USER" -d "$TARGET_DB" -v ON_ERROR_STOP=1 -c \
  "CREATE EXTENSION IF NOT EXISTS btree_gist;" >/dev/null

echo "[restore-db] running pg_restore into '${TARGET_DB}'..."
MSYS_NO_PATHCONV=1 compose exec -T db pg_restore \
  -U "$DB_USER" \
  -d "$TARGET_DB" \
  --no-owner \
  --no-acl \
  --exit-on-error \
  --single-transaction \
  "$TMP_IN_CONTAINER"

echo "[restore-db] restored '${TARGET_DB}'. Summary of populated tables:"
compose exec -T db psql -U "$DB_USER" -d "$TARGET_DB" -At -c \
  "SELECT relname, n_live_tup FROM pg_stat_user_tables WHERE n_live_tup > 0 ORDER BY relname;" | \
  awk -F'|' '{ printf "[restore-db]   %-28s %s rows\n", $1, $2 }'
