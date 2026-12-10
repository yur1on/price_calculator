"""Per-organization opt-in; the absence of the new table keeps legacy intake usable."""

from django.db import connection

from .models import Organization, RepairWorkPolicy


def policy_table_available():
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s)", [RepairWorkPolicy._meta.db_table])
            return cursor.fetchone()[0] is not None
    return RepairWorkPolicy._meta.db_table in connection.introspection.table_names()


def repair_tasks_enabled(organization):
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR or not policy_table_available():
        return False
    return RepairWorkPolicy.objects.filter(organization=organization, enabled=True).exists()


def new_repair_schema_available():
    """Fail closed on installations which have not applied the complete schema."""
    if connection.vendor != "postgresql":
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('tenancy_repairsystempolicy'), to_regclass('tenancy_repairadvanceoperation'), to_regclass('tenancy_experimentalrepairworkspace')")
        return all(cursor.fetchone())


def new_repair_enabled(organization):
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR or not new_repair_schema_available():
        return False
    from .models import RepairSystemPolicy
    return RepairSystemPolicy.objects.filter(organization=organization, enabled=True).exists()
