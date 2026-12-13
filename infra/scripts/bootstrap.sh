#!/usr/bin/env bash
# Prepare a fresh checkout: pinned Node, Python and frontend dependencies, the
# browser of the end-to-end tests, git hooks.
#
# Prerequisites
#   uv      https://docs.astral.sh/uv/   (downloads Python 3.12 by itself)
#   pnpm    version pinned in package.json ("packageManager")
#   Node    version pinned in .nvmrc; activated through fnm or nvm when a version
#           manager is installed, otherwise it must already be the active node.
#
# Usage:  bash infra/scripts/bootstrap.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

log() { printf '[bootstrap] %s\n' "$*"; }
die() { printf '[bootstrap] error: %s\n' "$*" >&2; exit 1; }

need() {
  command -v "$1" >/dev/null 2>&1 || die "$1 is required but was not found on PATH"
}

# --- Node: activate the version pinned in .nvmrc ---------------------------------------------
use_pinned_node() {
  local want have fnm candidate
  want="$(tr -d '[:space:]' < .nvmrc)"
  have="$(node --version 2>/dev/null | tr -d 'v' || true)"
  if [ "$have" = "$want" ]; then
    log "node $have"
    return
  fi

  fnm="$(command -v fnm 2>/dev/null || true)"
  if [ -z "$fnm" ] && [ -n "${FNM_DIR:-}" ]; then
    # Portable fnm install: the binary sits next to the node-versions directory.
    for candidate in "$FNM_DIR/fnm" "$FNM_DIR/bin/fnm" "$FNM_DIR/bin/fnm.exe"; do
      if [ -x "$candidate" ]; then fnm="$candidate"; break; fi
    done
  fi
  if [ -n "$fnm" ]; then
    eval "$("$fnm" env --shell bash)"
    "$fnm" install "$want"
    "$fnm" use "$want"
    log "node $(node --version | tr -d 'v') via fnm"
    return
  fi

  if [ -s "${NVM_DIR:-$HOME/.nvm}/nvm.sh" ]; then
    # shellcheck disable=SC1090
    . "${NVM_DIR:-$HOME/.nvm}/nvm.sh"
    nvm install "$want" >/dev/null
    nvm use "$want" >/dev/null
    log "node $(node --version | tr -d 'v') via nvm"
    return
  fi

  die "Node $want is required (.nvmrc); found node ${have:-none} and no fnm or nvm."
}

need git
need uv
use_pinned_node
need pnpm

log "uv $(uv --version | awk '{print $2}')"
log "pnpm $(pnpm --version)"

uv sync --locked
log "python $(uv run --frozen python -c 'import platform, sys; print(platform.python_version())')"

pnpm install --frozen-lockfile
log "frontend dependencies installed"

# The browser the end-to-end tests run in, the one build of it Playwright names.
# Already there, this costs a moment.
pnpm --dir web exec playwright install chromium
log "browser for the end-to-end tests installed"

uv run --frozen pre-commit install
log "git hooks installed"

cat <<'NEXT'
[bootstrap] done. Common commands:
  uv run pytest              tests
  uv run ruff check .        lint      |  uv run ruff format .   format
  uv run pyright             types
  pnpm lint                  web       |  pnpm typecheck | pnpm test | pnpm build
  pnpm test:all              every test, against the container stack
NEXT
