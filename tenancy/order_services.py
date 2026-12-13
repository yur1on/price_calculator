"""Read-only, explicitly projected repair data for tenant pages."""

from datetime import timedelta

from django.db.models import F, Q
from django.http import Http404

from crm.models import CRMOrder, CRMWorkItem
from .models import OrganizationMember


SAFE_FIELDS = (
    "id", "number", "is_quick", "quick_service_name", "status", "workflow_status_id", "workflow_revision", "workflow_status__name", "workflow_status__color", "order_type", "accepted_at", "client_id",
    "issued_at", "ready_at", "warranty_days", "warranty_started_at",
    "estimated_work_minutes_snapshot", "internal_note",
    "issue_description", "diagnostic_result", "condition_on_intake",
    "accessories_on_intake", "device__device_type", "device__brand",
    "device__model", "device__imei", "device__serial_number", "device__color",
    "client__name", "client__phone", "employee_id", "employee__name",
)


def orders_for_organization(organization, query="", include_annulled=False):
    """Quarantine inconsistent historical links and never select money columns."""
    rows = CRMOrder.objects.filter(
        organization=organization,
    ).filter(
        Q(is_quick=False, client__organization=organization, device__client__organization=organization,
          device__client_id=F("client_id")) | Q(is_quick=True, client__isnull=True, device__isnull=True),

        Q(workflow_status__isnull=True) | Q(workflow_status__organization=organization, workflow_status__system_state=F("status")),
        Q(employee__isnull=True) | Q(employee__organization=organization),
        Q(source_appointment__isnull=True) | Q(source_appointment__organization=organization),
        Q(warranty_source_order__isnull=True) | Q(warranty_source_order__organization=organization),
        Q(finance_repair__isnull=True) | Q(finance_repair__organization=organization),
    )
    query = query.strip()
    if not include_annulled:
        rows = rows.filter(annulment__isnull=True)
    if query:
        rows = rows.filter(
            Q(number__icontains=query) | Q(client__name__icontains=query)
            | Q(is_quick=True, issue_description__icontains=query) | Q(quick_service_name__icontains=query)
            | Q(device__brand__icontains=query) | Q(device__model__icontains=query)
            | Q(device__serial_number__icontains=query)
        )
    return rows.values(*SAFE_FIELDS).order_by("-accepted_at", "-id")


def decorate_order(row):
    row["status_label"] = row["workflow_status__name"] or dict(CRMOrder.Status.choices).get(row["status"], row["status"])
    row["status_color"] = row["workflow_status__color"] if row["workflow_status_id"] else None
    row["type_label"] = dict(CRMOrder.Type.choices).get(row["order_type"], row["order_type"])
    row["device_name"] = " ".join(filter(None, (row["device__brand"], row["device__model"]))) or row["device__device_type"] or ("Быстрый ремонт" if row["is_quick"] else "")
    row["warranty_until"] = (
        row["warranty_started_at"] + timedelta(days=row["warranty_days"])
        if row["warranty_started_at"] and row["warranty_days"] else None
    )
    row["allowed_statuses"] = [
        (value, label) for value, label in CRMOrder.Status.choices
        if value in CRMOrder.TRANSITIONS.get(row["status"], set())
        and value != CRMOrder.Status.ISSUED
    ]
    return row


def order_for_organization(organization, pk):
    row = orders_for_organization(organization, include_annulled=True).filter(pk=pk).first()
    if row is None:
        raise Http404
    row = decorate_order(row)
    row["work_names"] = list(CRMWorkItem.objects.filter(
        order_id=pk, order__organization=organization,
    ).values_list("name", flat=True))
    return row


def orders_visible_to_member(organization, user, member, query="", include_annulled=False):
    rows = orders_for_organization(organization, query, include_annulled=include_annulled)
    if member.role == OrganizationMember.Role.MASTER:
        from .staff_services import approved_master
        approved_master(organization, user, member)
        return rows
    if not OrganizationMember.objects.filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        role__in=(OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN),
        user__is_active=True, organization__is_active=True,
    ).exists():
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    return rows


def order_visible_to_member(organization, user, member, pk):
    if not orders_visible_to_member(organization, user, member, include_annulled=True).filter(pk=pk).exists():
        raise Http404
    return order_for_organization(organization, pk)


def order_writable_by_member(organization, user, member, pk):
    """Approved workshop operators may work on any order in their organization."""
    order = order_visible_to_member(organization, user, member, pk)
    if CRMOrder.objects.filter(pk=pk, annulment__isnull=False).exists():
        raise Http404
    return order
