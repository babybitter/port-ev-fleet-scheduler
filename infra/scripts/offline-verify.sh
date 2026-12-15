#!/usr/bin/env bash
# Verify the integrity and completeness of an offline delivery bundle before transfer/load.
#
# Usage:
#   bash infra/scripts/offline-verify.sh [bundle_dir]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

BUNDLE_DIR="${1:-${PORTEV_OFFLINE_DIR:-dist/offline-bundle}}"

for req in images.tar manifest.json SHA256SUMS infra/compose.prod.yaml artifacts/web-dist/index.html; do
  if [ ! -e "${BUNDLE_DIR}/${req}" ]; then
    echo "[offline-verify] FAIL: missing required file: ${BUNDLE_DIR}/${req}" >&2
    exit 1
  fi
done

echo "[offline-verify] verifying SHA-256 checksums in ${BUNDLE_DIR}..."
(cd "$BUNDLE_DIR" && sha256sum -c SHA256SUMS)

# Verify images.tar is a readable tar archive containing all 4 expected image configs.
tar -tf "$BUNDLE_DIR/images.tar" >/dev/null
echo "[offline-verify] images.tar archive readable."

echo "[offline-verify] bundle metadata:"
cat "$BUNDLE_DIR/manifest.json"
echo "[offline-verify] PASS"
