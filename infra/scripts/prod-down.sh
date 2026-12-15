#!/usr/bin/env bash
# Stop and remove containers of the production stack (infra/compose.prod.yaml).
#
#   bash infra/scripts/prod-down.sh             keep the named database volume
#   bash infra/scripts/prod-down.sh --volumes   also delete the production database volume
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

if [ "${1:-}" = "--volumes" ]; then
  PORTEV_COMPOSE_FILE="infra/compose.prod.yaml" compose down --volumes --remove-orphans
  echo "[prod-down] production containers and database volume were removed."
else
  PORTEV_COMPOSE_FILE="infra/compose.prod.yaml" compose down --remove-orphans
  echo "[prod-down] production containers were removed; the database volume is kept."
fi
