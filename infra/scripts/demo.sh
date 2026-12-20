#!/usr/bin/env bash
# Each demo is a complete local stack. No external network, plugin or shared database.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
port="${1:-8081}"
mode="${2:---build}"
case "$port" in
  8081) db_port=25481; route="/command/" ;;
  8082) db_port=25482; route="/compare?show=1" ;;
  *) echo "Usage: bash infra/scripts/demo.sh [8081|8082] [--build|--no-build|--stop]" >&2; exit 2 ;;
esac
project="portev-demo-$port"
export COMPOSE_PROJECT_NAME="$project" PORTEV_SKIP_DOTENV=1
export PORTEV_HTTP_BIND=127.0.0.1 PORTEV_HTTP_PORT="$port" PORTEV_DB_PORT="$db_port"
export PORTEV_STACK_COOKIE="portev_demo_$port"
export PORTEV_DB_NAME=portev PORTEV_DB_USER=portev PORTEV_DB_PASSWORD=portev
export PORTEV_ALLOWED_HOSTS="" PORTEV_ADMIN_CODE="" PORTEV_PROXY_KEY="" PORTEV_SECURE_COOKIES=false
if [ -f image-prefix ]; then
  export PORTEV_IMAGE_PREFIX="$(cat image-prefix)"
else
  export PORTEV_IMAGE_PREFIX="${PORTEV_IMAGE_PREFIX:-$project}"
fi
stack() {
  docker compose --project-name "$project" --file infra/compose.yaml "$@"
}
case "$mode" in
  --stop) stack stop; exit 0 ;;
  --build)
    if [ ! -f infra/docker/api.Dockerfile ]; then
      echo "Offline bundle: load images and use --no-build." >&2; exit 2
    fi
    export PORTEV_IMAGE_PREFIX="${project}"
    bash infra/scripts/up.sh --build-only ;;
  --no-build) ;;
  *) echo "Unknown mode: $mode" >&2; exit 2 ;;
esac
stack up --no-build --pull never --wait db
stack run --rm --no-deps --pull never api python -m portev.persistence upgrade
n="$(stack exec -T db psql -U portev -d portev -Atc 'SELECT count(*) FROM scenario' | tr -d '\r')"
if [ "$n" = 0 ]; then
  stack run --rm --no-deps --pull never api python -m portev.persistence import
fi
stack up --no-build --pull never --wait
echo "[demo] http://127.0.0.1:$port$route   volume: ${project}_pgdata"
echo "[demo] stop with: bash infra/scripts/demo.sh $port --stop"
