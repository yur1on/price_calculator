#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mode="${1:-all}"
case "$mode" in db|media|private_media|all) ;; *) echo "Usage: $0 [db|media|private_media|all]" >&2; exit 2;; esac
backup_dir="${TEHSFERA_BACKUP_DIR:?TEHSFERA_BACKUP_DIR must point outside the checkout}"
mkdir -p "$backup_dir"
backup_dir="$(cd "$backup_dir" && pwd -P)"
case "$backup_dir" in "$(pwd -P)"|"$(pwd -P)"/*) echo "Backup directory must be outside the checkout" >&2; exit 1;; esac
./scripts/check_disk.sh "$backup_dir"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
compose=(docker compose -p tehsfera -f docker-compose.yml)

if [ "$mode" = db ] || [ "$mode" = all ]; then
  target="$backup_dir/tehsfera-auto-db-$timestamp.dump"
  temp="$(mktemp "$target.XXXXXX")"
  trap 'rm -f "$temp"' EXIT
  "${compose[@]}" exec -T db sh -eu -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$temp"
  test -s "$temp"
  "${compose[@]}" exec -T db pg_restore -l < "$temp" > /dev/null
  mv "$temp" "$target"
  trap - EXIT
  echo "Database backup verified: $target"
fi

for kind in media private_media; do
  if [ "$mode" = "$kind" ] || [ "$mode" = all ]; then
    test -d "$kind"
    target="$backup_dir/tehsfera-auto-$kind-$timestamp.tar.gz"
    temp="$(mktemp "$target.XXXXXX")"
    trap 'rm -f "$temp"' EXIT
    tar -h -C . -czf "$temp" "$kind"
    gzip -t "$temp"
    tar -tzf "$temp" > /dev/null
    mv "$temp" "$target"
    trap - EXIT
    echo "Archive verified: $target"
  fi
done

# Only this script's own archives are subject to retention.
find "$backup_dir" -maxdepth 1 -type f -name 'tehsfera-auto-*' -mtime +30 -delete
