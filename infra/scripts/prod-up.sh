#!/usr/bin/env bash
# Start the hardened production stack (infra/compose.prod.yaml) without `docker compose build`.
#
#   bash infra/scripts/prod-up.sh             start from pre-built / offline-loaded images
#   bash infra/scripts/prod-up.sh --build     build images first via safe `docker build` loop
#   bash infra/scripts/prod-up.sh --no-migrate  skip one-shot Alembic upgrade before API start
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

DO_BUILD=0
DO_MIGRATE=1
for arg in "$@"; do
  case "$arg" in
    --build) DO_BUILD=1 ;;
    --no-migrate) DO_MIGRATE=0 ;;
    *)
      echo "[prod-up] unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

export PORTEV_COMPOSE_FILE="infra/compose.prod.yaml"
IMAGE_PREFIX="${PORTEV_IMAGE_PREFIX:-port-ev-fleet-scheduler}"

if [ "$DO_BUILD" -eq 1 ]; then
  docker build --file infra/docker/db.Dockerfile --tag "${IMAGE_PREFIX}-db:latest" infra
  docker build --file infra/docker/api.Dockerfile --tag "${IMAGE_PREFIX}-api:latest" . \
    ${PORTEV_PYPI_INDEX_URL:+--build-arg "PYPI_INDEX_URL=$PORTEV_PYPI_INDEX_URL"}
  docker build --file infra/docker/web.Dockerfile --tag "${IMAGE_PREFIX}-web:latest" . \
    ${PORTEV_NPM_REGISTRY:+--build-arg "NPM_REGISTRY=$PORTEV_NPM_REGISTRY"}
fi

for svc in db api web; do
  if ! docker image inspect "${IMAGE_PREFIX}-${svc}:latest" >/dev/null 2>&1; then
    if docker image inspect "${IMAGE_PREFIX}-${svc}" >/dev/null 2>&1; then
      docker tag "${IMAGE_PREFIX}-${svc}" "${IMAGE_PREFIX}-${svc}:latest"
    else
      echo "[prod-up] missing image ${IMAGE_PREFIX}-${svc}:latest. Run with --build or load an offline bundle first." >&2
      exit 1
    fi
  fi
done

# Stage 1: ensure PostgreSQL is healthy, then apply idempotent Alembic migrations via a
# one-shot container so a fresh empty named volume never traps the API in a crash loop.
compose up --no-build --wait db
if [ "$DO_MIGRATE" -eq 1 ]; then
  compose run --rm --no-deps api python -m portev.persistence upgrade
fi

# Stage 2: bring up API and nginx and wait until every service passes its healthcheck.
compose up --no-build --wait --remove-orphans

ADDRESS="$(compose port web 80)"
cat <<NEXT
[prod-up] production stack is healthy
[prod-up] page        http://${ADDRESS}
[prod-up] API health  http://${ADDRESS}/api/health
[prod-up] smoke       PORTEV_COMPOSE_FILE=infra/compose.prod.yaml bash infra/scripts/smoke.sh
[prod-up] stop        bash infra/scripts/prod-down.sh
NEXT
