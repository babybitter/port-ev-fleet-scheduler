#!/usr/bin/env bash
# Build the images, start the container stack and wait until every service is healthy.
#
# Images are built with `docker build`, one per service, and the stack is then started
# with `--no-build`. Compose's own builder runs all services in one Buildx solve, and
# Buildx uses the name of the build-context directory as a session key. When the
# checkout lives under a directory name with non-ASCII characters, that key is rejected
# by gRPC and `docker compose build` fails. `docker build` does not use that key, so
# this path works from any checkout location (docs/adr/0007).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/compose.sh
source infra/scripts/lib/compose.sh

# A .env file next to the repository root overrides the defaults. It is loaded here
# because the build steps below do not go through Compose's variable substitution.
if [ -f .env ] && [ "${PORTEV_SKIP_DOTENV:-0}" != "1" ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

# Must match the `image:` entries in infra/compose.yaml.
IMAGE_PREFIX="${PORTEV_IMAGE_PREFIX:-port-ev-fleet-scheduler}"

build_image() {
  local service="$1" dockerfile="$2" context="$3"
  shift 3
  docker build --file "$dockerfile" --tag "${IMAGE_PREFIX}-${service}" "$context" "$@"
}

build_image db infra/docker/db.Dockerfile infra
build_image api infra/docker/api.Dockerfile . ${PORTEV_PYPI_INDEX_URL:+--build-arg "PYPI_INDEX_URL=$PORTEV_PYPI_INDEX_URL"}
build_image web infra/docker/web.Dockerfile . ${PORTEV_NPM_REGISTRY:+--build-arg "NPM_REGISTRY=$PORTEV_NPM_REGISTRY"}

if [ "${1:-}" = "--build-only" ]; then exit 0; fi
compose up --no-build --wait --remove-orphans

ADDRESS="$(compose port web 80)"
cat <<NEXT
[up] the stack is healthy
[up] page        http://${ADDRESS}
[up] API health  http://${ADDRESS}/api/health
[up] check       bash infra/scripts/smoke.sh
[up] logs        bash infra/scripts/logs.sh
[up] stop        bash infra/scripts/down.sh
NEXT
