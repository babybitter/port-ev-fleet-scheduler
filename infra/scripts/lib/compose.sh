# Shared by the stack scripts: resolves `compose` to the project's Compose file.
#
# Set PORTEV_COMPOSE_FILE (e.g. infra/compose.prod.yaml) to target a non-default
# Compose profile. A `.env` file next to the repository root overrides defaults
# and is passed explicitly so scripts behave identically from any working directory.
compose() {
  local file="${PORTEV_COMPOSE_FILE:-infra/compose.yaml}"
  local args=(docker compose --file "$file")
  if [ -f .env ]; then args+=(--env-file .env); fi
  "${args[@]}" "$@"
}
