#!/usr/bin/env bash
# Back up the PostgreSQL database (running in Docker named volume) to a custom-format
# pg_dump archive plus a SHA-256 checksum file. Never touches or bind-mounts pgdata.
#
# Usage:
#   bash infra/scripts/backup-db.sh [output_file]
#   PORTEV_COMPOSE_FILE=infra/compose.prod.yaml bash infra/scripts/backup-db.sh dist/backups/prod.dump
set -euo pipefail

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

DB_USER="${PORTEV_DB_USER:-portev}"
DB_NAME="${PORTEV_DB_NAME:-portev}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${1:-dist/backups/${DB_NAME}-${STAMP}.dump}"
OUT_DIR="$(dirname "$OUT_FILE")"
mkdir -p "$OUT_DIR"

CID="$(compose ps -q db)"
if [ -z "$CID" ]; then
  echo "[backup-db] error: db container is not running under ${PORTEV_COMPOSE_FILE:-infra/compose.yaml}" >&2
  exit 1
fi

TMP_IN_CONTAINER="/tmp/portev-backup-${STAMP}.dump"
cleanup() {
  MSYS_NO_PATHCONV=1 compose exec -T db rm -f "$TMP_IN_CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "[backup-db] dumping database '${DB_NAME}' from container ${CID:0:12}..."
MSYS_NO_PATHCONV=1 compose exec -T db pg_dump \
  -U "$DB_USER" \
  -d "$DB_NAME" \
  --format=custom \
  --compress=6 \
  --no-owner \
  --no-acl \
  --file="$TMP_IN_CONTAINER"

MSYS_NO_PATHCONV=1 compose exec -T db cat "$TMP_IN_CONTAINER" > "$OUT_FILE"

# Verify non-empty archive and write sidecar SHA-256 checksum.
if [ ! -s "$OUT_FILE" ]; then
  echo "[backup-db] error: backup file is empty: $OUT_FILE" >&2
  exit 1
fi

HASH="$(sha256sum "$OUT_FILE" | awk '{print $1}')"
printf '%s  %s\n' "$HASH" "$(basename "$OUT_FILE")" > "${OUT_FILE}.sha256"

SIZE_BYTES="$(wc -c < "$OUT_FILE" | tr -d '[:space:]')"
echo "[backup-db] wrote ${OUT_FILE} (${SIZE_BYTES} bytes, sha256=${HASH:0:16}...)"
echo "[backup-db] checksum saved to ${OUT_FILE}.sha256"
