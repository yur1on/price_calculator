#!/usr/bin/env bash
set -euo pipefail
archive="${1:?Usage: verify_backup.sh ARCHIVE}"
test -s "$archive"
case "$archive" in
  *.dump) docker compose -p tehsfera -f docker-compose.yml exec -T db pg_restore -l < "$archive" > /dev/null ;;
  *.tar.gz) gzip -t "$archive" && tar -tzf "$archive" > /dev/null ;;
  *) echo "Unsupported archive type" >&2; exit 2 ;;
esac
echo "Archive structure verified: $archive"
