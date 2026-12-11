#!/usr/bin/env bash
# Stop and remove the containers of the stack.
#
#   bash infra/scripts/down.sh             keep the database volume
#   bash infra/scripts/down.sh --volumes   also delete the database volume
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

if [ "${1:-}" = "--volumes" ]; then
  compose down --volumes --remove-orphans
  echo "[down] containers and the database volume were removed."
else
  compose down --remove-orphans
  echo "[down] containers were removed; the database volume is kept. Add --volumes to delete it."
fi
