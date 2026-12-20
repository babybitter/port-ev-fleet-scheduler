#!/usr/bin/env bash
# Check a running stack end to end: page, API and WebSocket, each reached through nginx.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

ADDRESS="$(compose port web 80)"
if [ -z "${PORTEV_STACK_COOKIE:-}" ]; then
  export PORTEV_STACK_COOKIE="$(compose exec -T api printenv PORTEV_SESSION_COOKIE | tr -d '\r')"
fi
PORTEV_STACK_URL="http://${ADDRESS}" uv run --frozen pytest tests/test_stack_smoke.py -v "$@"
