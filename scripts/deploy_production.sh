#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
test "${CONFIRM_TEHSFERA_DEPLOY:-}" = "yes" || { echo "Explicit deploy confirmation required" >&2; exit 2; }
test "$(git branch --show-current)" = main || { echo "Production checkout must be on main" >&2; exit 2; }
test -z "$(git status --porcelain --untracked-files=no)" || { echo "Tracked files changed; aborting" >&2; exit 2; }
test "$(git ls-files .env media private_media | wc -l | tr -d ' ')" = 0 || {
  echo "Tracked environment/media files require the one-time cutover described in DEPLOYMENT_SAFETY.md" >&2
  exit 2
}
test -f .env || { echo "Untracked .env is required" >&2; exit 2; }
test "${SEED_DATA:-0}" = 0 || { echo "SEED_DATA must be 0" >&2; exit 2; }
backup_dir="${TEHSFERA_BACKUP_DIR:?Backup directory required}"
test -d "$backup_dir" || { echo "Backup directory must be prepared outside the checkout" >&2; exit 2; }
./scripts/check_disk.sh .
./scripts/check_disk.sh "$backup_dir"
compose=(docker compose -p tehsfera -f docker-compose.yml)
"${compose[@]}" config --quiet
expected_db="$("${compose[@]}" config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["db"]["environment"]["POSTGRES_DB"])')"
test -n "$expected_db"
previous_container="$("${compose[@]}" ps -q web)"
test -n "$previous_container" || { echo "Running web container required" >&2; exit 2; }
previous_image="$(docker inspect --format '{{.Image}}' "$previous_container")"
mkdir -p .deploy-state
printf '%s\n' "$previous_image" > .deploy-state/previous-image-id

release="$(git rev-parse --short=12 HEAD)"
export TEHSFERA_IMAGE="tehsfera-web:$release"
docker build -t "$TEHSFERA_IMAGE" .
docker run --rm --entrypoint sh "$TEHSFERA_IMAGE" -c 'test -s /app/static/repair/react/app.js && test -s /app/static/repair/react/app.css'
./scripts/check_disk.sh .
./scripts/check_disk.sh "$backup_dir"
"${compose[@]}" run --rm --no-deps --entrypoint python -e EXPECTED_PRODUCTION_DB="$expected_db" web scripts/check_migrations.py
./scripts/backup.sh db
static_archive="$backup_dir/tehsfera-auto-static-$release-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
static_temp="$(mktemp "$static_archive.XXXXXX")"
trap 'rm -f "$static_temp"' EXIT
"${compose[@]}" run --rm --no-deps --entrypoint tar web -C /app/staticfiles -czf - . > "$static_temp"
gzip -t "$static_temp"
tar -tzf "$static_temp" > /dev/null
mv "$static_temp" "$static_archive"
trap - EXIT
printf '%s\n' "$static_archive" > .deploy-state/previous-static-archive
"${compose[@]}" run --rm --no-deps --entrypoint python web manage.py migrate --noinput
"${compose[@]}" run --rm --no-deps --entrypoint python web manage.py collectstatic --noinput --verbosity 0
"${compose[@]}" run --rm --no-deps --entrypoint sh web -c 'test -s /app/staticfiles/repair/react/app.js && test -s /app/staticfiles/repair/react/app.css'
image_js_sha="$(docker run --rm --entrypoint sha256sum "$TEHSFERA_IMAGE" /app/static/repair/react/app.js | awk '{print $1}')"
static_js_sha="$("${compose[@]}" run --rm --no-deps --entrypoint sha256sum web /app/staticfiles/repair/react/app.js | awk '{print $1}')"
test "$image_js_sha" = "$static_js_sha" || { echo "React JS differs between image and static volume" >&2; exit 1; }
served_js_sha="$(curl --fail --silent --show-error --max-time 30 "https://tehsfera.by/static/repair/react/app.js?release=$release" | sha256sum | awk '{print $1}')"
test "$image_js_sha" = "$served_js_sha" || { echo "Caddy serves a different React JS asset" >&2; exit 1; }
"${compose[@]}" up -d --no-deps --no-build --force-recreate web
web_container="$("${compose[@]}" ps -q web)"
test -n "$web_container"
for attempt in $(seq 1 36); do
  health="$(docker inspect --format '{{.State.Health.Status}}' "$web_container")"
  if [ "$health" = healthy ]; then break; fi
  if [ "$health" = unhealthy ]; then echo "Web healthcheck failed" >&2; exit 1; fi
  sleep 5
done
test "${health:-}" = healthy || { echo "Web healthcheck timed out" >&2; exit 1; }
for path in / /repairs/ /accounts/login/; do
  curl --fail --silent --show-error --max-time 10 --output /dev/null "https://tehsfera.by$path"
done
"${compose[@]}" up -d --no-deps --no-build --force-recreate bot
bot_container="$("${compose[@]}" ps -q bot)"
test "$(docker inspect --format '{{.State.Running}}' "$bot_container")" = true
./scripts/check_disk.sh .
echo "Deployment completed: $release; previous image id saved in .deploy-state/previous-image-id"
