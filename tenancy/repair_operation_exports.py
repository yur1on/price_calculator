"""Tenant XLSX endpoints used by the original repair workspace."""

from django.http import Http404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from finance.models import Supplier
from finance.services import resolve_period
from finance.supplier_ledger import supplier_ledger

from .export_services import add_supplier_correction_sheet, cash_export_rows, stock_export_rows, workbook_response
from .finance_services import require_finance
from .models import FinancialPermissionGrant
from .stock_services import require_purchasing


def _tenant_supplier_filter(request):
    raw = request.GET.get("supplier", "").strip()
    if not raw:
        return None
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19:
        raise Http404
    supplier_id = int(raw)
    if not 0 < supplier_id <= 2**63 - 1:
        raise Http404
    if not Supplier.objects.filter(pk=supplier_id, organization=request.organization).exists():
        raise Http404
    return supplier_id


@never_cache
@require_GET
def supplier_reconciliation_export(request, slug, pk):
    require_purchasing(request)
    supplier = Supplier.objects.filter(pk=pk, organization=request.organization).first()
    if supplier is None:
        raise Http404
    if request.GET.get("period"):
        start, end, _ = resolve_period(request)
    else:
        start = end = None
    ledger = supplier_ledger(supplier, start, end, organization=request.organization)
    period_text = "Всё время" if start is None else f"{start:%d.%m.%Y} — {end:%d.%m.%Y}"
    summary = ledger["summary"]
    rows = [
        [row.date, row.operation_label, row.document, row.description, row.quantity,
         row.unit_price, row.debit or None, row.return_amount or None,
         row.payment or None, row.adjustment or None, row.balance, row.comment]
        for row in ledger["rows"]
    ]
    rows.extend([
        [], ["ИТОГО"],
        ["Начальное сальдо", None, None, None, None, None, summary["opening"]],
        ["Закупки за период", None, None, None, None, None, summary["received"]],
        ["Оплаты за период", None, None, None, None, None, summary["paid"]],
        ["Возвраты и зачёты", None, None, None, None, None, summary["credits_total"]],
        ["Конечное сальдо", None, None, None, None, None, summary["closing"]],
    ])
    start_name = start.isoformat() if start else "all"
    end_name = end.isoformat() if end else "all"
    return workbook_response(
        title="Сверка", subtitle=f"Сверка с поставщиком · {supplier.name}",
        period_text=period_text,
        headers=["Дата", "Тип операции", "Документ", "Деталь", "Количество", "Цена", "Поставка", "Возврат / зачёт", "Оплата", "Корректировка", "Сальдо", "Комментарий"],
        rows=rows, widths=[14, 25, 18, 35, 12, 14, 16, 18, 16, 18, 18, 42],
        filename=f"supplier-reconciliation-{supplier.pk}-{start_name}-{end_name}.xlsx",
    )


@never_cache
@require_GET
def stock_history_export(request, slug):
    require_purchasing(request)
    start, end, _ = resolve_period(request)
    part_query = request.GET.get("part", "").strip()[:120]
    supplier_id = _tenant_supplier_filter(request)
    rows = stock_export_rows(request.organization, start, end, part_query, supplier_id)
    return workbook_response(
        title="Движение деталей", subtitle=f"Движение запчастей · {request.organization.name}",
        period_text=f"{start:%d.%m.%Y} — {end:%d.%m.%Y}",
        headers=["Дата", "Наименование детали", "Тип движения", "Количество", "Закупочная стоимость", "Связанный ремонт", "Поставщик"],
        rows=[[row.date, row.part, row.movement_type, row.quantity, row.unit_cost, row.repair, row.supplier] for row in rows],
        widths=[14, 35, 34, 13, 22, 20, 30],
        filename=f"stock-movements-{request.organization.slug}-{start:%Y%m%d}-{end:%Y%m%d}.xlsx",
    )


@never_cache
@require_GET
def cash_export(request, slug):
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.VIEW_FINANCE)
    start, end, _ = resolve_period(request)
    rows = cash_export_rows(request.organization, start, end)
    response = workbook_response(
        title="Движение денег", subtitle=f"Движение денежных средств · {request.organization.name}",
        period_text=f"{start:%d.%m.%Y} — {end:%d.%m.%Y}",
        headers=["Дата операции", "Тип операции", "Категория", "Описание", "Сумма", "Связанный ремонт", "Ответственный сотрудник"],
        rows=[[row.date, row.operation_type, row.category, row.description, row.amount, row.repair, row.employee] for row in rows],
        widths=[14, 24, 24, 45, 16, 20, 28],
        filename=f"cash-flow-{request.organization.slug}-{start:%Y%m%d}-{end:%Y%m%d}.xlsx",
    )
    return add_supplier_correction_sheet(response, request.organization, start, end)
