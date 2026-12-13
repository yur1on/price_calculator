"""Tenant-only document settings and receipt data; no legacy singleton/events."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404

from crm.models import CRMDocumentSettings, CRMEvent, CRMOrder

from .models import OrganizationMember, RepairTask, RepairWorkLog
from .models import FinancialPermissionGrant
from .services import has_financial_permission


def require_document_owner(*, organization, user, member, lock=False):
    rows = OrganizationMember.objects
    if lock:
        rows = rows.select_for_update()
    current = rows.filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        user__is_active=True, organization__is_active=True,
    ).first()
    if current is None or not (
        current.role == OrganizationMember.Role.OWNER
        or (
            current.role == OrganizationMember.Role.ADMIN
            and has_financial_permission(
                member=current, code=FinancialPermissionGrant.Code.MANAGE_WORKSHOP_SETTINGS,
            )
        )
    ):
        raise PermissionDenied


@transaction.atomic
def save_document_settings(*, organization, user, member, form):
    require_document_owner(organization=organization, user=user, member=member, lock=True)
    if not form.is_valid():
        raise ValidationError("Некорректные реквизиты мастерской.")
    configuration = CRMDocumentSettings.objects.select_for_update().filter(organization=organization).first()
    if configuration is None:
        configuration = CRMDocumentSettings(
            organization=organization, workshop_name=organization.name,
        )
    for field in form.Meta.fields:
        setattr(configuration, field, form.cleaned_data[field])
    configuration.full_clean()
    configuration.save()
    return configuration


def effective_document_contacts(configuration, organization):
    """Return current contacts while retaining explicit document overrides."""
    return {
        "address": (configuration.address or organization.address or "").strip(),
        "phone": (configuration.phone or organization.contact_phone or "").strip(),
    }


def require_document_printer(*, organization, user, member):
    """Operational printing is independent of document template administration."""
    from .lifecycle_services import require_lifecycle_writer
    return require_lifecycle_writer(organization=organization, user=user, member=member)


def document_for_organization(*, organization, user, member, pk, allow_issued_warranty=False):
    # Documents expose customer contacts and prices. Only the issued warranty
    # additionally permits an administrator explicitly granted issue rights.
    issuer_only = False
    try:
        require_document_printer(organization=organization, user=user, member=member)
    except PermissionDenied:
        if not allow_issued_warranty:
            raise
        from .issue_services import require_issue_permission
        require_issue_permission(organization=organization, user=user, member=member)
        issuer_only = True
    order = CRMOrder.objects.filter(
        pk=pk, organization=organization, client__organization=organization,
        device__client__organization=organization, device__client_id=F("client_id"),
    ).filter(
        Q(workflow_status__isnull=True) | Q(workflow_status__organization=organization, workflow_status__system_state=F("status")),
        Q(employee__isnull=True) | Q(employee__organization=organization),
        Q(source_appointment__isnull=True) | Q(source_appointment__organization=organization),
        Q(warranty_source_order__isnull=True) | Q(warranty_source_order__organization=organization),
        Q(finance_repair__isnull=True) | Q(finance_repair__organization=organization),
    ).select_related("client", "device", "employee").prefetch_related(
        "work_items", "part_usages__part_item__receipt__part",
    ).first()
    if order is None:
        raise Http404
    if issuer_only and order.status != CRMOrder.Status.ISSUED:
        raise PermissionDenied
    configuration = CRMDocumentSettings.for_organization(organization)
    return order, configuration


def warranty_performed_works(*, organization, order):
    """A print projection; priced lines and factual records retain their own sources."""
    rows = []
    notes = []
    tasks = list(RepairTask.objects.filter(
        organization=organization, order=order,
    ).select_related("price_item").order_by("created_at", "pk")) if order.work_policy_version == 2 else []
    task_by_price = {task.price_item_id: task for task in tasks if task.price_item_id}
    logs = list(RepairWorkLog.objects.filter(
        organization=organization, order=order,
    ).order_by("created_at", "pk"))
    logs_by_task = {}
    logs_by_price = {}
    for log in logs:
        if log.task_id:
            logs_by_task.setdefault(log.task_id, []).append(log)
        if log.price_item_id:
            logs_by_price.setdefault(log.price_item_id, []).append(log)
    used_log_ids = set()

    for work in order.work_items.all():
        task = task_by_price.get(work.pk)
        details = list(logs_by_task.get(task.pk, [])) if task else []
        details.extend(log for log in logs_by_price.get(work.pk, []) if log.pk not in {item.pk for item in details})
        used_log_ids.update(log.pk for log in details)
        rows.append({
            "name": work.name, "description": work.comment,
            "details": [log.description for log in details if log.description != work.name],
            "quantity": work.quantity, "amount": work.total,
        })

    for task in tasks:
        if task.price_item_id or task.state != RepairTask.State.DONE:
            continue
        details = logs_by_task.get(task.pk, [])
        used_log_ids.update(log.pk for log in details)
        rows.append({
            "name": task.title, "description": "",
            "details": [log.description for log in details],
            "quantity": None, "amount": None,
        })

    # Without an explicit task link, a factual note cannot safely be claimed as
    # the same priced work just because its text matches a CRMWorkItem name.
    # Keep it within this section as a note rather than a second priced line.
    structured_rows = bool(rows)
    for log in logs:
        if log.pk in used_log_ids:
            continue
        if structured_rows:
            notes.append({"label": "Фактически выполнено", "description": log.description})
        else:
            rows.append({"name": log.description, "description": "", "details": [],
                         "quantity": None, "amount": None})

    event = CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.STATUS,
        description__startswith="Ремонт завершён. Результат: ",
    ).filter(
        Q(workflow_to_system=CRMOrder.Status.READY) | Q(workflow_to_system__isnull=True),
    ).order_by("-created_at", "-pk").first()
    if event:
        result = event.description[len("Ремонт завершён. Результат: "):].split(
            ". Причина незавершённых задач:", 1,
        )[0].strip()
        # The React completion flow writes the same author's factual log first,
        # then its status event. Both records remain intact, but print once.
        represented = any(
            log.description == result and log.author_id == event.author_id
            and log.created_at <= event.created_at for log in logs
        )
        if result and not represented:
            if rows:
                notes.append({"label": "Итог ремонта", "description": result})
            else:
                rows.append({"name": result, "description": "", "details": [],
                             "quantity": None, "amount": None})
    return {"rows": rows, "notes": notes}


def receipt_for_organization(*, organization, user, member, pk):
    return document_for_organization(
        organization=organization, user=user, member=member, pk=pk,
    )
