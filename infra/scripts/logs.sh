#!/usr/bin/env bash
# Follow the logs of the stack, or of one service: bash infra/scripts/logs.sh api
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

exec compose logs --follow "$@"
