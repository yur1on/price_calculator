"""Stable PostgreSQL expression used by repair status uniqueness migrations."""

from django.db import models


class RepairStatusICULower(models.Func):
    template = 'LOWER(%(expressions)s COLLATE "und-x-icu")'
    arity = 1
    output_field = models.CharField()

    def as_sqlite(self, compiler, connection, **kwargs):
        # The directory app already installs a deterministic Unicode lowercase
        # function on each SQLite connection, including migration connections.
        return self.as_sql(compiler, connection, template="directory_lower(%(expressions)s)")
