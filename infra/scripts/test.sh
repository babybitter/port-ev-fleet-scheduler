#!/usr/bin/env bash
# Run every test of the project in one go, and stop at the first that fails.
#
#   the stack            images built from this checkout, started, waited for,
#                        and the database of the stack brought to its latest revision
#   uv run pytest        every Python test: its own temporary databases on the
#                        server of the stack, the API and the pages of the stack
#                        over HTTP, and the coverage floor in pyproject.toml
#   pnpm test:coverage   the unit tests of the frontend, with its coverage floor
#   pnpm test:e2e        the shell in a browser, against the stack
#
# Prerequisites
#   Docker Desktop running
#   bash infra/scripts/bootstrap.sh run once
#   the browser of Playwright:  pnpm --dir web exec playwright install chromium
#
# Usage:  bash infra/scripts/test.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

log() { printf '[test] %s\n' "$*"; }
die() { printf '[test] error: %s\n' "$*" >&2; exit 1; }
need() {
  command -v "$1" >/dev/null 2>&1 || die "$1 is required but was not found on PATH"
}

# A .env file next to the repository root overrides the defaults, as for up.sh.
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

need docker
need curl
need uv
need pnpm

# Playwright says where it would put each part of the browser, and marks a part
# that is whole. Without one, the end-to-end tests would fail after everything
# else has run.
browser_is_whole() {
  local part
  while IFS= read -r part; do
    [ -f "$part/INSTALLATION_COMPLETE" ] || return 1
  done < <(pnpm --dir web exec playwright install --dry-run chromium 2>/dev/null |
    tr -d '\r' | sed -n 's/^ *Install location: *//p')
}
if ! browser_is_whole; then
  die "the browser of Playwright is not installed. Run: pnpm --dir web exec playwright install chromium"
fi

# The stack is built from the working tree, so that what is tested is what is
# here and not an image left over from an earlier change.
log "building the images and starting the stack"
BUILD_LOG="$(mktemp)"
if ! bash infra/scripts/up.sh >"$BUILD_LOG" 2>&1; then
  cat "$BUILD_LOG" >&2
  rm -f "$BUILD_LOG"
  die "the stack did not come up. Is Docker Desktop running? The log above says what went wrong."
fi
rm -f "$BUILD_LOG"

# Both services are bound to one address of this machine with a published port.
# Bound to every address, or to all of IPv6, they are reached over the loopback.
where() {
  local published host port
  published="$(compose port "$1" "$2")"
  host="${published%:*}"
  port="${published##*:}"
  case "$host" in 0.0.0.0 | '*' | '::' | '[::]') host=127.0.0.1 ;; esac
  printf '%s %s\n' "$host" "$port"
}
read -r WEB_HOST WEB_PORT <<<"$(where web 80)"
read -r DB_HOST DB_PORT <<<"$(where db 5432)"
STACK="http://${WEB_HOST}:${WEB_PORT}"

if ! curl --fail --silent --show-error --max-time 10 "$STACK/api/ready" >/dev/null; then
  die "the stack is up but not ready at $STACK/api/ready. bash infra/scripts/logs.sh says why."
fi
log "stack at $STACK"

# The tests are told where the stack is. Given explicitly, the database address
# has to work: the suite fails instead of skipping its database tests.
DATABASE_URL="postgresql+psycopg://${PORTEV_DB_USER:-portev}:${PORTEV_DB_PASSWORD:-portev}@${DB_HOST}:${DB_PORT}/${PORTEV_DB_NAME:-portev}"
export PORTEV_STACK_URL="$STACK"
export PORTEV_TEST_DATABASE_URL="$DATABASE_URL"

# A test sends a command through the API to the database of the stack itself.
# The API does not migrate it when it starts, so on a clean machine its tables
# are not there yet. Where they already are, this changes nothing.
log "database: bringing the database of the stack to its latest revision"
PORTEV_DATABASE_URL="$DATABASE_URL" uv run --frozen python -m portev.persistence upgrade

# The browser tests need the standard scenarios. Never re-import over existing data.
SCENARIOS="$(compose exec -T db psql -U "${PORTEV_DB_USER:-portev}" -d "${PORTEV_DB_NAME:-portev}" -Atc 'SELECT count(*) FROM scenario' | tr -d '\r')"
if [ "$SCENARIOS" = 0 ]; then
  log "database: loading the standard scenarios into the empty stack"
  PORTEV_DATABASE_URL="$DATABASE_URL" uv run --frozen python -m portev.persistence import
fi

log "python: every test, with the coverage floor"
uv run --frozen pytest --cov

log "frontend: the unit tests, with the coverage floor"
pnpm --dir web test:coverage

log "frontend: end to end, in a browser, against the stack"
pnpm --dir web test:e2e

log "every test passed"
