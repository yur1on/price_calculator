#!/usr/bin/env bash
set -euo pipefail
path="${1:-.}"
minimum_kb="${MIN_FREE_KB:-5242880}"
case "$minimum_kb" in *[!0-9]*|'') echo "MIN_FREE_KB must be numeric" >&2; exit 2;; esac
available_kb="$(df -Pk "$path" | awk 'NR==2 {print $4}')"
if [ "$available_kb" -lt "$minimum_kb" ]; then
  echo "Insufficient free space at $path: ${available_kb} KiB available; ${minimum_kb} required" >&2
  exit 1
fi
echo "Free-space check passed at $path: ${available_kb} KiB"
