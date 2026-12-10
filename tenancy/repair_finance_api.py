"""Read-only DEVICE_REPAIR finance projection backed by existing Django reports."""

from datetime import date, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import F, Prefetch
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from crm.models import CRMOrder
from finance.models import RepairFinance, RepairPart

from .export_services import cash_export_rows
from .finance_presentation import overview_context
from .finance_services import require_finance
from .manual_part_costs import manual_parts_from_events, manual_parts_prefetch
from .repair_finance_write_api import finance_entry_operation_available
from .models import FinancialPermissionGrant, Organization


def _period(request):
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        return None, JsonResponse({"error": "Часовой пояс мастерской не настроен."}, status=400)
    today = timezone.now().astimezone(zone).date()
    preset = request.GET.get("period", "month")
    if preset == "today":
        start = end = today
    elif preset == "week":
        start, end = today - timedelta(days=today.weekday()), today
    elif preset == "month":
        start, end = today.replace(day=1), today
    elif preset == "last_month":
        end = today.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
    elif preset == "custom":
        try:
            start = date.fromisoformat(request.GET["from"])
            end = date.fromisoformat(request.GET["to"])
        except (KeyError, ValueError):
            return None, JsonResponse({"error": "Укажите корректные даты начала и конца."}, status=400)
        if start > end:
            return None, JsonResponse({"error": "Начало периода не может быть позже конца."}, status=400)
    else:
        return None, JsonResponse({"error": "Неизвестный период."}, status=400)
    return {"preset": preset, "from": start.isoformat(), "to": end.isoformat(),
            "today": today.isoformat(), "timezone": zone.key, "start": start, "end": end}, None


def _pagination(page):
    return {
        "page": page.number,
        "total": page.paginator.count,
        "total_pages": page.paginator.num_pages,
        "has_next": page.has_next(),
        "has_previous": page.has_previous(),
    }


def _repair_rows(organization, start, end, page_number):
    orders = CRMOrder.objects.filter(
        organization=organization, client__organization=organization,
        device__client__organization=organization, device__client_id=F("client_id"),
    ).select_related("device").prefetch_related("work_items", manual_parts_prefetch())
    parts = RepairPart.objects.filter(
        part_item__receipt__organization=organization,
        part_item__receipt__part__organization=organization,
    ).select_related("part_item__receipt__part")
    repairs = RepairFinance.objects.filter(
        organization=organization, date__range=(start, end),
    ).select_related("employee").prefetch_related(
        Prefetch("crm_order", queryset=orders, to_attr="report_order"),
        Prefetch("repair_parts", queryset=parts, to_attr="report_parts"),
    ).order_by("-date", "-pk")
    page = Paginator(repairs, 15).get_page(page_number)
    items = []
    for repair in page:
        order = repair.report_order
        items.append({
            "id": repair.pk,
            "date": repair.date.isoformat(),
            "description": order.device.display_name if order else repair.description,
            "order_number": order.number if order else None,
            "order_url": reverse("tenant_crm:repair_react_order_detail",
                                 kwargs={"slug": organization.slug, "pk": order.pk}) if order else None,
            "employee": repair.employee.name if repair.employee.organization_id == organization.pk else None,
            "revenue": str(repair.revenue),
            "paid": str(order.paid_amount) if order else None,
            "part_cost": str(repair.part_cost),
            "manual_part_cost": str(repair.manual_part_cost),
            "manual_parts": manual_parts_from_events(order.recorded_manual_part_events)
            if order and order.status == CRMOrder.Status.ISSUED else [],
            "master_salary": str(repair.master_salary),
            "workshop_profit": str(repair.workshop_profit),
            "works": [{"name": work.name, "total": str(work.total)} for work in order.work_items.all()] if order else [],
            "parts": [{"name": str(part.part_item.receipt.part), "cost": str(part.cost_used)} for part in repair.report_parts],
        })
    return {"items": items, "pagination": _pagination(page)}


@never_cache
@require_GET
def overview(request, slug):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.VIEW_FINANCE)
    period, error = _period(request)
    if error is not None:
        return error
    page_text = request.GET.get("page", "1")
    repair_page = request.GET.get("repair_page", "1")
    for number in (page_text, repair_page):
        if not number.isascii() or not number.isdecimal() or len(number) > 9 or int(number) < 1:
            return JsonResponse({"error": "Некорректный номер страницы."}, status=400)
    start, end = period.pop("start"), period.pop("end")
    values = overview_context(request.organization, start, end)
    chart = values["chart_data"]
    chart_max = max((float(row[key]) for row in chart for key in ("revenue", "other_income", "expenses")), default=0)
    for row in chart:
        row["bar_percent"] = {
            key: round(float(row[key]) / chart_max * 100, 1) if chart_max else 0
            for key in ("revenue", "other_income", "expenses")
        }
    try:
        require_finance(request.organization, request.user, request.tenant.member,
                        FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
        can_manage = finance_entry_operation_available()
    except PermissionDenied:
        can_manage = False
    rows = list(reversed(cash_export_rows(request.organization, start, end)))
    paginator = Paginator(rows, 15)
    page = paginator.get_page(int(page_text))
    return JsonResponse({
        "period": period,
        "can_manage_entries": can_manage,
        "summary": {key: str(value) for key, value in values["summary"].items()},
        "chart_data": chart,
        "expense_categories": [
            {"name": row["category__name"], "total": str(row["total"]), "percent": float(row["percent"])}
            for row in values["expense_categories"]
        ],
        "repairs": _repair_rows(request.organization, start, end, int(repair_page)),
        "operations": {
            "items": [{"date": row.date.isoformat(), "type": row.operation_type,
                       "category": row.category, "description": row.description,
                       "amount": str(row.amount), "repair": row.repair,
                       "employee": row.employee,
                       "entry_kind": ("income" if row.stable_key[0] == 20 else "expense" if row.stable_key[0] == 30 else None) if can_manage else None,
                       "entry_id": row.stable_key[1] if can_manage and row.stable_key[0] in (20, 30) else None} for row in page.object_list],
            "pagination": _pagination(page),
        },
    })
