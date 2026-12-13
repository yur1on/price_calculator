"""Fail closed before any unreviewed production schema change."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")

import django

django.setup()

from django.db import connection
from django.db.migrations.executor import MigrationExecutor


expected = os.environ.get("EXPECTED_PRODUCTION_DB")
if not expected:
    raise SystemExit("EXPECTED_PRODUCTION_DB is required")
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database()")
    actual = cursor.fetchone()[0]
if actual != expected:
    raise SystemExit("Database name mismatch; migration aborted")

executor = MigrationExecutor(connection)
plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
for migration, backwards in plan:
    if backwards:
        raise SystemExit("Backward migration plan is forbidden")
    print(f"Pending migration: {migration.app_label}.{migration.name}")
if plan:
    print("Manual migration review and application required before deployment", file=sys.stderr)
    raise SystemExit(2)
print("Database identity and migration safety check passed")
