"""Tenant-scoped React adapter for existing repair stock operations."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from crm.models import CRMOrder, CRMOrderPartUsage
from finance.models import PartItem

from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .order_services import order_visible_to_member
from .services import has_financial_permission
from .stock_services import install_tenant_part, require_stock_view, return_tenant_part


def _access(request, order_id):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_stock_view(request)
    order_visible_to_member(request.organization, request.user, request.tenant.member, order_id)


def _blocked(order):
    if order.status in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        return "Детали выданного или отменённого ремонта изменять нельзя."
    finance_ids = set(CRMOrderPartUsage.objects.filter(order=order).values_list("finance_repair_id", flat=True))
    if order.finance_repair_id:
        finance_ids.add(order.finance_repair_id)
    if finance_ids:
        from finance.models import RepairFinance
        if RepairFinance.objects.filter(pk__in=finance_ids, payroll_snapshots__isnull=False).exists():
            return "Ремонт включён в закрытый расчёт зарплаты."
    return ""


@never_cache
@require_GET
def parts(request, slug, pk):
    _access(request, pk)
    order = CRMOrder.objects.only("id", "status", "finance_repair_id", "employee_id").get(pk=pk, organization=request.organization)
    rows = CRMOrderPartUsage.objects.filter(
        order=order, part_item__receipt__organization=request.organization,
    ).select_related("part_item__receipt__part").order_by("-installed_at", "-pk")
    blocked_reason = _blocked(order)
    member = request.tenant.member
    if member.role == OrganizationMember.Role.MASTER and order.employee_id != member.employee_id:
        blocked_reason = "Изменять детали может только назначенный мастер."
    can_view_finance = member.role == OrganizationMember.Role.OWNER or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=FinancialPermissionGrant.Code.VIEW_FINANCE,
        )
    )
    finance = None
    if can_view_finance and order.finance_repair_id:
        from finance.models import RepairFinance
        repair = RepairFinance.objects.filter(pk=order.finance_repair_id, organization=request.organization).first()
        if repair:
            finance = {"revenue": str(repair.revenue), "part_cost": str(repair.part_cost),
                       "repair_margin": str(repair.repair_margin)}
    return JsonResponse({
        "can_manage": not bool(blocked_reason), "blocked_reason": blocked_reason,
        "finance": finance,
        "items": [{
            "id": row.pk, "item_id": row.part_item_id,
            "code": row.part_item.inventory_code,
            "name": row.part_item.receipt.part.name,
            "status": row.status, "installed_at": row.installed_at.isoformat(),
            "removed_at": row.removed_at.isoformat() if row.removed_at else None,
        } for row in rows],
    })


@never_cache
@require_GET
def available(request, slug, pk):
    _access(request, pk)
    query = request.GET.get("q", "").strip()
    if len(query) > 120:
        return JsonResponse({"error": "Поисковый запрос слишком длинный."}, status=400)
    base = PartItem.objects.filter(
        status=PartItem.Status.IN_STOCK,
        receipt__organization=request.organization,
        receipt__part__organization=request.organization,
        receipt__supplier__organization=request.organization,
    )
    rows = base.select_related("receipt__part").order_by("-pk")
    if query:
        search = Q(receipt__part__name__icontains=query)
        if query.upper().startswith("P") and query[1:].isascii() and query[1:].isdecimal():
            search |= Q(pk=int(query[1:]))
        rows = rows.filter(search)
    found = list(rows[:30])
    catalog_ids = {row.receipt.part_id for row in found}
    quantities = dict(base.filter(receipt__part_id__in=catalog_ids).values_list(
        "receipt__part_id",
    ).annotate(quantity=Count("pk")))
    return JsonResponse({"items": [{
        "id": row.pk, "code": row.inventory_code, "name": row.receipt.part.name,
        "brand": row.receipt.part.brand, "device_model": row.receipt.part.device_model,
        "catalog_id": row.receipt.part_id,
        "available_quantity": quantities.get(row.receipt.part_id, 0),
    } for row in found]})


def _operation_error(exc):
    if isinstance(exc, ValidationError):
        message = " ".join(exc.messages)
    else:
        message = "Склад изменился. Обновите карточку и повторите действие."
    return JsonResponse({"error": message}, status=409)


@never_cache
@require_POST
def install(request, slug, pk):
    _access(request, pk)
    raw = request.POST.get("item_id", "")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 18 or int(raw) < 1:
        return JsonResponse({"error": "Выберите деталь со склада."}, status=400)
    try:
        usage = install_tenant_part(request, pk, int(raw))
    except (ValidationError, IntegrityError) as exc:
        # An inventory item has a single active usage. A replay after a lost
        # response can report that same usage without a second stock movement.
        existing = CRMOrderPartUsage.objects.filter(
            order_id=pk, order__organization=request.organization,
            part_item_id=int(raw), status=CRMOrderPartUsage.Status.INSTALLED,
            installed_by=request.user,
            part_item__receipt__organization=request.organization,
        ).first()
        if existing is not None:
            return JsonResponse({"id": existing.pk, "changed": False})
        return _operation_error(exc)
    return JsonResponse({"id": usage.pk, "changed": True}, status=201)


@never_cache
@require_POST
def return_item(request, slug, pk, usage_pk):
    _access(request, pk)
    try:
        return_tenant_part(request, pk, usage_pk)
    except (ValidationError, IntegrityError) as exc:
        return _operation_error(exc)
    return JsonResponse({"changed": True})
