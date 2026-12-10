"""Provision workflow anchors omitted by the legacy organization migration."""
import uuid
from django.db import migrations

STATUSES = (
    ("accepted", "Принято", "#64748B"),
    ("diagnostic", "Диагностика", "#3B82F6"),
    ("approval", "Ожидает согласования", "#F59E0B"),
    ("waiting_part", "Ожидает деталь", "#8B5CF6"),
    ("repair", "В ремонте", "#0EA5E9"),
    ("ready", "Готово к выдаче", "#10B981"),
    ("issued", "Выдано", "#059669"),
    ("canceled", "Отказ / отмена", "#EF4444"),
)
TRANSITIONS = {
    "accepted": ("diagnostic", "repair", "canceled"),
    "diagnostic": ("approval", "waiting_part", "repair", "ready", "canceled"),
    "approval": ("waiting_part", "repair", "canceled"),
    "waiting_part": ("repair", "canceled"),
    "repair": ("waiting_part", "ready", "canceled"),
    "ready": ("issued",),
}

def provision(apps, schema_editor):
    alias = schema_editor.connection.alias
    Organization = apps.get_model("tenancy", "Organization")
    Status = apps.get_model("tenancy", "OrganizationRepairStatus")
    Transition = apps.get_model("tenancy", "OrganizationRepairTransition")
    for organization in Organization.objects.using(alias).filter(slug="tehsfera"):
        # An existing customized graph belongs to the administrator.
        if Status.objects.using(alias).filter(organization_id=organization.pk).exists():
            continue
        anchors = {}
        for position, (code, label, color) in enumerate(STATUSES):
            anchors[code] = Status.objects.using(alias).create(
                id=uuid.uuid5(uuid.NAMESPACE_URL, f"tehsfera:repair-status:{organization.public_id}:{code}"),
                organization_id=organization.pk, system_state=code, is_system=True,
                name=label, color=color, display_order=position,
            )
        for source, targets in TRANSITIONS.items():
            for target in targets:
                Transition.objects.using(alias).create(
                    organization_id=organization.pk, from_status_id=anchors[source].pk,
                    to_status_id=anchors[target].pk,
                )

class Migration(migrations.Migration):
    dependencies = [("tenancy", "0006_preserve_admin_access")]
    operations = [migrations.RunPython(provision, migrations.RunPython.noop)]
