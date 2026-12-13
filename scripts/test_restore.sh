#!/usr/bin/env bash
set -euo pipefail
archive="${1:?Usage: test_restore.sh DATABASE_DUMP}"
test "${CONFIRM_ISOLATED_RESTORE:-}" = yes || { echo "Explicit isolated-restore confirmation required" >&2; exit 2; }
test -s "$archive"
test -n "${TEST_RESTORE_HOST:-}" && test -n "${TEST_RESTORE_DB:-}" && test -n "${TEST_RESTORE_USER:-}"
case "$TEST_RESTORE_DB" in tehsfera_restore_*) ;; *) echo "TEST_RESTORE_DB must start with tehsfera_restore_" >&2; exit 2;; esac
test "$TEST_RESTORE_HOST" != db || { echo "Use an isolated PostgreSQL host" >&2; exit 2; }
export PGHOST="$TEST_RESTORE_HOST" PGPORT="${TEST_RESTORE_PORT:-5432}" PGUSER="$TEST_RESTORE_USER" PGPASSWORD="${TEST_RESTORE_PASSWORD:-}" PGDATABASE="$TEST_RESTORE_DB"
tables="$(psql -At -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'")"
test "$tables" = 0 || { echo "Restore target must be an empty dedicated database" >&2; exit 2; }
pg_restore --exit-on-error --no-owner --no-acl --dbname "$TEST_RESTORE_DB" "$archive"
tables="$(psql -At -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'")"
test "$tables" -gt 0
echo "Isolated restore passed: $tables public tables"
