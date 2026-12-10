from django.db.models import F, Q
"""Tenant API for version 2 repair work; no React client is enabled yet."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from crm.models import CRMOrder, CRMOrderPartUsage, CRMWorkItem
from .models import OrganizationMember
from .lifecycle_services import completion_warnings

from .repair_task_services import TaskOperationConflict, apply_task_action, create_task, task_rows, _snapshot


def _allowed(request, names):
    if set(request.POST) - set(names) - {"csrfmiddlewaretoken"}:
        raise PermissionDenied


def _required(value):
    if value is None or value == "1" or value == "true":
        return True
    if value == "0" or value == "false":
        return False
    raise ValidationError("Некорректный признак обязательной работы.")


def _error(exc):
    return JsonResponse({"error": exc.messages[0]}, status=409 if isinstance(exc, TaskOperationConflict) else 400)


@never_cache
@require_http_methods(["GET", "POST"])
def tasks(request, slug, pk):
    member = request.tenant.member
    if request.method == "GET":
        try:
            rows = task_rows(organization=request.organization, user=request.user, member=member, order_id=pk)
        except ValidationError as exc:
            return _error(exc)
        executors = OrganizationMember.objects.filter(
            organization=request.organization, role=OrganizationMember.Role.MASTER,
            status=OrganizationMember.Status.APPROVED, user__is_active=True,
            employee__organization=request.organization, employee__is_active=True,
            
        ).filter(Q(employee__user__isnull=True) | Q(employee__user_id=F("user_id"))).select_related("employee").order_by("employee__name", "pk")
        price_items = CRMWorkItem.objects.filter(order_id=pk, order__organization=request.organization).order_by("pk")
        installed_parts = CRMOrderPartUsage.objects.filter(
            order_id=pk, order__organization=request.organization,
            status=CRMOrderPartUsage.Status.INSTALLED,
            part_item__receipt__organization=request.organization,
        ).select_related("part_item__receipt__part").order_by("pk")
        order = CRMOrder.objects.get(pk=pk, organization=request.organization)
        _, ready_warnings = completion_warnings(order)
        return JsonResponse({"items": [{
            **_snapshot(row),
            "results": [{"id": log.pk, "description": log.description,
                         "author": log.author.get_full_name() or log.author.get_username(),
                         "created_at": log.created_at.isoformat()}
                        for log in row.results.select_related("author").order_by("created_at", "pk")],
            "part_usage_ids": list(row.part_links.values_list("part_usage_id", flat=True)),
            "action_url": reverse("tenant_crm:repair_react_task_action_api", kwargs={"slug": slug, "pk": pk, "task_pk": row.pk}),
        } for row in rows],
            "executors": [{"employee_id": row.employee_id, "name": row.employee.name} for row in executors],
            "price_items": [{"id": row.pk, "name": row.name, "total": str(row.total)} for row in price_items],
            "installed_parts": [{"id": row.pk, "name": row.part_item.receipt.part.name} for row in installed_parts],
            "ready_warnings": ready_warnings,
        })
    _allowed(request, {"title", "plan_description", "executor_id", "is_required", "price_item_id", "operation_key"})
    try:
        item, changed = create_task(
            organization=request.organization, user=request.user, member=member, order_id=pk,
            title=request.POST.get("title"), plan_description=request.POST.get("plan_description", ""),
            executor_id=request.POST.get("executor_id"),
            is_required=_required(request.POST.get("is_required")),
            price_item_id=request.POST.get("price_item_id"), operation_key=request.POST.get("operation_key"),
        )
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({"item": item, "changed": changed}, status=201 if changed else 200)


@never_cache
@require_POST
def task_action(request, slug, pk, task_pk):
    _allowed(request, {"action", "expected_revision", "operation_key", "executor_id", "description", "part_usage_id", "result_kind"})
    try:
        item, changed = apply_task_action(
            organization=request.organization, user=request.user, member=request.tenant.member,
            order_id=pk, task_id=task_pk, action=request.POST.get("action"),
            expected_revision=request.POST.get("expected_revision"),
            operation_key=request.POST.get("operation_key"), executor_id=request.POST.get("executor_id"),
            description=request.POST.get("description"), part_usage_id=request.POST.get("part_usage_id"),
            result_kind=request.POST.get("result_kind"),
        )
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({"item": item, "changed": changed}, status=200)
