"""Read-only workflow projection and explicit defaults for new repair organizations."""

import uuid

from django.core.exceptions import ValidationError
from django.db import connection, transaction

from crm.models import CRMOrder

from .models import Organization, OrganizationRepairStatus, OrganizationRepairTransition


COLORS = {
    "accepted": "#64748B", "diagnostic": "#3B82F6",
    "approval": "#F59E0B", "waiting_part": "#8B5CF6",
    "repair": "#0EA5E9", "ready": "#10B981",
    "issued": "#059669", "canceled": "#EF4444",
}


def repair_status_schema_ready():
    tables = set(connection.introspection.table_names())
    return {
        "tenancy_organizationrepairstatus",
        "tenancy_organizationrepairtransition",
    }.issubset(tables)


def system_status_id(organization, code):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"tehsfera:repair-status:{organization.public_id}:{code}")


def locked_workflow_transition(*, organization, order, target_id=None, target_system=None):
    """Lock source, target and edge after the caller has locked the order.

    Graph editors must lock the same organization/status rows before changing edges.
    A missing workflow_status is resolved from the persisted system state without
    rewriting the old order.
    """
    source_id = order.workflow_status_id
    if source_id is None:
        source_id = OrganizationRepairStatus.objects.filter(
            organization=organization, is_system=True, system_state=order.status,
        ).values_list("pk", flat=True).first()
    if target_id is None:
        target_id = OrganizationRepairStatus.objects.filter(
            organization=organization, is_system=True, system_state=target_system,
        ).values_list("pk", flat=True).first()
    rows = list(OrganizationRepairStatus.objects.select_for_update().filter(
        organization=organization, pk__in=(source_id, target_id),
    ).order_by("pk"))
    by_id = {row.pk: row for row in rows}
    source, target = by_id.get(source_id), by_id.get(target_id)
    if source is None or target is None or source.system_state != order.status:
        raise ValidationError("Состояние ремонта не согласовано со справочником статусов.")
    if target_system is not None and target.system_state != target_system:
        raise ValidationError("Целевой статус не соответствует системному состоянию.")
    if not target.is_active:
        raise ValidationError("Целевой статус отключён.")
    if source.pk != target.pk:
        edge = OrganizationRepairTransition.objects.select_for_update().filter(
            organization=organization, from_status=source, to_status=target,
        ).first()
        if edge is None or not edge.is_active:
            raise ValidationError("Этот переход статуса недоступен.")
    return source, target


@transaction.atomic
def ensure_repair_statuses(organization):
    """Provision system rows for a newly onboarded DEVICE_REPAIR organization."""
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        return
    if not repair_status_schema_ready():
        return
    Organization.objects.select_for_update().get(pk=organization.pk)
    anchors = {}
    for position, (code, label) in enumerate(CRMOrder.Status.choices):
        row, _ = OrganizationRepairStatus.objects.get_or_create(
            organization=organization, system_state=code, is_system=True,
            defaults={
                "id": system_status_id(organization, code), "name": label,
                "color": COLORS[code], "display_order": position,
            },
        )
        anchors[code] = row
    for source, targets in CRMOrder.TRANSITIONS.items():
        for target in targets:
            OrganizationRepairTransition.objects.get_or_create(
                organization=organization,
                from_status=anchors[source], to_status=anchors[target],
            )


def status_catalog(organization):
    """Never write on GET; absent rows use the existing system vocabulary."""
    if not repair_status_schema_ready():
        rows = []
        edges = []
    else:
        rows = list(OrganizationRepairStatus.objects.filter(
            organization=organization,
        ).order_by("display_order", "name", "id"))
        edges = list(OrganizationRepairTransition.objects.filter(
            organization=organization,
        ).select_related("from_status", "to_status").order_by("id"))
    by_system = {row.system_state: row for row in rows if row.is_system}
    output = []
    for position, (code, label) in enumerate(CRMOrder.Status.choices):
        if code not in by_system:
            output.append({
                "id": None, "system_state": code, "name": label,
                "color": COLORS[code], "display_order": position,
                "is_active": True, "is_system": True, "source": "fallback",
            })
    output += [{
        "id": str(row.pk), "system_state": row.system_state,
        "name": row.name, "color": row.color,
        "display_order": row.display_order, "is_active": row.is_active,
        "is_system": row.is_system, "source": "stored",
    } for row in rows]
    output.sort(key=lambda row: (row["display_order"], row["name"], row["id"] or ""))
    transitions = [{
        "id": edge.pk,
        "from_id": str(edge.from_status_id), "to_id": str(edge.to_status_id),
        "is_active": edge.is_active,
    } for edge in edges]
    return output, transitions


def allowed_display_transitions(organization, order_row):
    """Read-only configured choices; the lifecycle service still validates POST."""
    source_id = order_row["workflow_status_id"]
    if source_id is None:
        source_id = OrganizationRepairStatus.objects.filter(
            organization=organization, is_system=True, system_state=order_row["status"],
        ).values_list("pk", flat=True).first()
    if source_id is None:
        return []
    return [edge.to_status for edge in OrganizationRepairTransition.objects.filter(
        organization=organization, from_status_id=source_id, is_active=True,
        to_status__organization=organization, to_status__is_active=True,
    ).select_related("to_status").order_by("to_status__display_order", "to_status__name")]
