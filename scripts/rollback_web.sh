#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
test "${CONFIRM_SCHEMA_COMPATIBLE_ROLLBACK:-}" = yes || {
  echo "Operator must verify schema compatibility before rollback" >&2; exit 2;
}
image_id="$(cat .deploy-state/previous-image-id)"
static_archive="$(cat .deploy-state/previous-static-archive)"
test -s "$static_archive"
gzip -t "$static_archive"
tar -tzf "$static_archive" > /dev/null
docker image inspect "$image_id" > /dev/null
export TEHSFERA_IMAGE="tehsfera-web:rollback"
docker tag "$image_id" "$TEHSFERA_IMAGE"
docker compose -p tehsfera -f docker-compose.yml run --rm --no-deps --entrypoint tar web -C /app/staticfiles -xzf - < "$static_archive"
docker compose -p tehsfera -f docker-compose.yml up -d --no-deps --no-build --force-recreate web
echo "Previous web image started. Verify HTTP and decide separately whether to update bot."
