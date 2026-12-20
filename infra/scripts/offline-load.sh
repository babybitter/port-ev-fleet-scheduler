#!/usr/bin/env bash
# Load Docker images from an offline delivery bundle and start the hardened production
# stack without pulling base images or downloading packages from the internet.
#
# Usage:
#   bash infra/scripts/offline-load.sh <bundle_dir> [--no-start]
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: bash infra/scripts/offline-load.sh <bundle_dir> [--no-start]" >&2
  exit 2
fi

BUNDLE_DIR="$1"
NO_START=0
if [ "${2:-}" = "--no-start" ]; then
  NO_START=1
fi

echo "[offline-load] verifying bundle integrity before docker load..."
bash "$(dirname "${BASH_SOURCE[0]}")/offline-verify.sh" "$BUNDLE_DIR"

echo "[offline-load] loading Docker images from ${BUNDLE_DIR}/images.tar..."
docker load -i "${BUNDLE_DIR}/images.tar"

if [ "$NO_START" -eq 1 ]; then
  echo "[offline-load] images loaded (--no-start specified)."
  exit 0
fi

echo "[offline-load] starting hardened production stack from loaded images..."
if [ -f "$BUNDLE_DIR/image-prefix" ]; then
  export PORTEV_IMAGE_PREFIX="$(cat "$BUNDLE_DIR/image-prefix")"
fi
bash "$BUNDLE_DIR/infra/scripts/prod-up.sh"
