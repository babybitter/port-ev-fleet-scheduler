# Shared by the stack scripts: resolves `compose` to the project's Compose file.
#
# A `.env` file next to the repository root overrides the defaults declared in
# infra/compose.yaml. It is passed explicitly so the scripts behave the same from
# any working directory.
compose() {
  local args=(docker compose --file infra/compose.yaml)
  if [ -f .env ]; then args+=(--env-file .env); fi
  "${args[@]}" "$@"
}
