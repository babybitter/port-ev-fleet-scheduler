#!/usr/bin/env bash
# Build an air-gapped offline delivery bundle containing:
#   - Docker image archive (db, api, web, plus pinned postgres:17.12-bookworm base)
#   - Pre-built frontend static dist extracted from the web image
#   - Production & dev Compose manifests, lifecycle/backup/offline scripts, and dataset
#   - Bundle metadata (manifest.json) and SHA-256 checksums (SHA256SUMS)
#
# Output defaults to `dist/offline-bundle` (gitignored; stays on E: drive on this machine).
#
# Usage:
#   bash infra/scripts/offline-pack.sh [output_dir] [--with-dataset]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

OUT_DIR="${1:-${PORTEV_OFFLINE_DIR:-dist/offline-bundle}}"
WITH_DATASET=0
for arg in "$@"; do
  if [ "$arg" = "--with-dataset" ]; then
    WITH_DATASET=1
  fi
done
IMAGE_PREFIX="${PORTEV_IMAGE_PREFIX:-port-ev-fleet-scheduler}"
IMAGES=(
  "${IMAGE_PREFIX}-db:latest"
  "${IMAGE_PREFIX}-api:latest"
  "${IMAGE_PREFIX}-web:latest"
  "postgres:17.12-bookworm"
)

# Ensure images exist and have :latest tags (reusing dev images if already built).
for svc in db api web; do
  if ! docker image inspect "${IMAGE_PREFIX}-${svc}:latest" >/dev/null 2>&1; then
    if docker image inspect "${IMAGE_PREFIX}-${svc}" >/dev/null 2>&1; then
      docker tag "${IMAGE_PREFIX}-${svc}" "${IMAGE_PREFIX}-${svc}:latest"
    else
      echo "[offline-pack] missing image ${IMAGE_PREFIX}-${svc}:latest. Run bash infra/scripts/up.sh or prod-up.sh --build first." >&2
      exit 1
    fi
  fi
done

if ! docker image inspect "postgres:17.12-bookworm" >/dev/null 2>&1; then
  echo "[offline-pack] pulling postgres:17.12-bookworm..."
  docker pull postgres:17.12-bookworm
fi

if [ -e "$OUT_DIR" ]; then
  echo "[offline-pack] choose a new output directory, already exists: $OUT_DIR" >&2
  exit 1
fi
mkdir -p "$OUT_DIR/infra" "$OUT_DIR/artifacts" "$OUT_DIR/dataset"

echo "[offline-pack] exporting 4 Docker images to ${OUT_DIR}/images.tar..."
docker save -o "$OUT_DIR/images.tar" "${IMAGES[@]}"

echo "[offline-pack] extracting pre-built frontend bundle from ${IMAGE_PREFIX}-web:latest..."
WEB_CID="$(docker create "${IMAGE_PREFIX}-web:latest")"
trap 'docker rm -f "$WEB_CID" >/dev/null 2>&1 || true' EXIT
docker cp "$WEB_CID:/usr/share/nginx/html" "$OUT_DIR/artifacts/web-dist"
docker rm -f "$WEB_CID" >/dev/null 2>&1 || true
trap - EXIT

echo "[offline-pack] copying Compose files, scripts, and contract snapshot..."
cp infra/compose.yaml infra/compose.prod.yaml "$OUT_DIR/infra/"
cp -R infra/scripts "$OUT_DIR/infra/scripts"
mkdir -p "$OUT_DIR/contracts"
cp contracts/openapi/openapi.json "$OUT_DIR/contracts/openapi.json"
cp .env.example "$OUT_DIR/.env.example"
cp docs/guides/comparison-and-demo.md "$OUT_DIR/START-HERE.md"
printf '%s\n' "$IMAGE_PREFIX" > "$OUT_DIR/image-prefix"

if command -v uv >/dev/null 2>&1; then
  uv export --frozen --no-dev --package portev-api --no-emit-workspace \
    --output-file "$OUT_DIR/artifacts/requirements-api.txt" >/dev/null 2>&1 || true
fi

DATASET_LINE='  "dataset_source": "API image /app/docs/数据集",'
if [ "$WITH_DATASET" -eq 1 ]; then
  cp -R docs/数据集/. "$OUT_DIR/dataset/"
  DATASET_LINE='  "dataset_dir": "dataset",'
fi

GIT_COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
SOURCE_STATE="clean"
if [ -n "$(git status --porcelain -- apps libs web infra contracts pyproject.toml uv.lock pnpm-lock.yaml .dockerignore)" ]; then
  SOURCE_STATE="working-tree"
fi
CREATED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
cat > "$OUT_DIR/manifest.json" <<EOF
{
  "bundle_version": "1.0",
  "project": "port-ev-fleet-scheduler",
  "git_commit": "${GIT_COMMIT}",
  "source_state": "${SOURCE_STATE}",
  "created_at": "${CREATED_AT}",
  "images": [
    "${IMAGE_PREFIX}-db:latest",
    "${IMAGE_PREFIX}-api:latest",
    "${IMAGE_PREFIX}-web:latest",
    "postgres:17.12-bookworm"
  ],
${DATASET_LINE}
  "frontend_dist": "artifacts/web-dist"
}
EOF

(
  cd "$OUT_DIR"
  find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)

echo "[offline-pack] bundle ready at ${OUT_DIR}"
du -sh "$OUT_DIR" "$OUT_DIR/images.tar" "$OUT_DIR/artifacts/web-dist" 2>/dev/null || ls -lh "$OUT_DIR"
echo "[offline-pack] verify with: bash infra/scripts/offline-verify.sh \"${OUT_DIR}\""
