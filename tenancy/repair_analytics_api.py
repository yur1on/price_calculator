"""Original repair analytics JSON and worksheet exports."""

from datetime import timedelta
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from crm.analytics import build_analytics
from crm.models import CRMOrder
from finance.services import resolve_period

from .export_services import workbook_bytes
from .finance_services import require_finance
from .models import FinancialPermissionGrant, Organization


@require_GET
def analytics(request, slug):
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.VIEW_FINANCE)
    return redirect(reverse("tenant_crm:repair_react_analytics", kwargs={"slug": slug}, query=request.GET))


def _analytics_period(request):
    if request.GET.get("period") == "7days":
        end = timezone.localdate()
        return end - timedelta(days=6), end, "7days"
    return resolve_period(request)


@never_cache
@require_GET
def repair_analytics_api(request, slug):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.VIEW_FINANCE)
    from .repair_finance_api import _repair_rows

    page = request.GET.get("repair_page", "1")
    if not page.isascii() or not page.isdecimal() or len(page) > 9 or int(page) < 1:
        return JsonResponse({"error": "Некорректный номер страницы."}, status=400)
    start, end, preset = _analytics_period(request)
    data = build_analytics(start, end, organization=request.organization)
    params = urlencode({"period": preset, "from": start.isoformat(), "to": end.isoformat()})
    routes = {"slug": slug}
    return JsonResponse({
        "period": {"preset": preset, "from": start.isoformat(), "to": end.isoformat()},
        "accepted": data["accepted_count"],
        "issued": data["issued_count"],
        "canceled": data["canceled_count"],
        "warranty": data["warranty_count"],
        "average_check": data["average_check"] if data["commercial_count"] else None,
        "commercial_count": data["commercial_count"],
        "finance": data["summary"],
        "repairs": _repair_rows(request.organization, start, end, int(page)),
        "masters": [
            {"id": row["employee"].pk, "name": row["employee"].name,
             "issued": row["issued"], "planned_minutes": row["minutes"], "ready_average": row["duration"],
             "warranty": row["warranty"], "salary": row["salary"]}
            for row in data["master_rows"]
        ],
        "status_durations": [
            {"code": row["status"], "label": row["label"], "duration": row["duration"],
             "samples": row["samples"], "hours": row["hours"]}
            for row in sorted(data["status_duration_rows"],
                              key=lambda row: CRMOrder.Status.values.index(row["status"]))
        ],
        "history_sample": data["history_sample"],
        "stock": data["stock"],
        "suppliers": [
            {"name": row["supplier__name"], "receipts": row["receipts"], "parts": row["parts"],
             "purchased": row["purchased"], "warranties": row["warranties"]}
            for row in data["supplier_rows"]
        ],
        "trend": data["trend"],
        "speed": {
            "ready_average": data["ready_duration"], "ready_median": data["ready_median"],
            "issue_average": data["issue_duration"], "ready_count": data["duration_sample"],
        },
        "appointments": data["appointment_stats"],
        "active": data["active_count"],
        "attention_count": data["attention_count"],
        "statuses": data["status_rows"],
        "flow": [{"label": row["label"], "accepted": row["accepted"], "issued": row["issued"]}
                 for row in data["flow"]],
        "devices": [
            {"name": " ".join(filter(None, (row["device__brand"], row["device__model"]))) or "Модель не указана",
             "count": row["count"]}
            for row in data["device_rows"]
        ],
        "works": [{"name": row["name"], "count": row["count"]} for row in data["work_rows"]],
        "attention": [
            {"number": order.number, "device": order.device.display_name, "status": order.get_status_display(),
             "age": order.status_age_label,
             "url": reverse("tenant_crm:repair_react_order_detail", kwargs={**routes, "pk": order.pk})}
            for order in data["attention"]
        ],
        "report_url": f'{reverse("tenant_crm:analytics", kwargs=routes)}?{params}',
        "export_url": f'{reverse("tenant_crm:analytics_export", kwargs=routes)}?{params}',
    })


@require_GET
def analytics_export(request, slug):
    from openpyxl import Workbook

    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.VIEW_FINANCE)
    start, end, _ = _analytics_period(request)
    data = build_analytics(start, end, organization=request.organization)
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    summary.append([request.organization.name, f"{start:%d.%m.%Y} — {end:%d.%m.%Y}"])
    summary.append(["Выручка", data["summary"]["revenue"]])
    summary.append(["Чистый результат", data["summary"]["net_profit"]])
    summary.append(["Принято", data["accepted_count"]])
    summary.append(["Выдано", data["issued_count"]])
    summary.append(["Средний чек", data["average_check"]])
    sheets = {
        "Repairs": (["Дата", "Номер", "Описание", "Мастер", "Выручка", "Детали", "Зарплата до распределения", "Результат"],
                    [[row.date, row.crm_order.number if hasattr(row, "crm_order") else "", row.description,
                      row.employee.name, row.revenue, row.part_cost, row.master_salary, row.workshop_profit]
                     for row in data["finance_repairs"]]),
        "Masters": (["Мастер", "Выдано", "Нагрузка, мин", "Средний цикл", "Гарантийные", "Начислено"],
                    [[row["employee"].name, row["issued"], row["minutes"], row["duration"],
                      row["warranty"], row["salary"]] for row in data["master_rows"]]),
        "Appointments": (["Создано", "Стали ремонтом", "No show", "Отменено", "Конверсия, %"],
                         [[data["appointment_stats"][key]
                           for key in ("total", "converted", "no_show", "canceled", "conversion")]]),
        "Warranty": (["Гарантийных обращений", "Связано с исходным ремонтом"],
                     [[data["warranty_count"], data["warranty_linked"]]]),
        "Suppliers": (["Поставщик", "Поступлений", "Деталей", "Закупка", "Гарантий"],
                      [[row["supplier__name"], row["receipts"], row["parts"], row["purchased"],
                        row["warranties"]] for row in data["supplier_rows"]]),
    }
    for title, (headers, rows) in sheets.items():
        sheet = book.create_sheet(title)
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
    response = HttpResponse(workbook_bytes(book), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="tehsfera-analytics-{start:%Y%m%d}-{end:%Y%m%d}.xlsx"'
    return response
