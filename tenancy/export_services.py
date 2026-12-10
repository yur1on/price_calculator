"""Read-only tenant export datasets and shared XLSX presentation."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.http import HttpResponse
from django.db.models import Q
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from crm.models import CRMOrderPartUsage
from finance.models import (
    Expense, OtherIncome, RepairFinance, SalaryPayment, StockReceipt,
    SupplierPayment, SupplierReturn, WarehouseIssue,
)


def workbook_bytes(workbook):
    """Preserve text from CRM records as text in Excel."""
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


@dataclass(frozen=True)
class CashExportRow:
    date: date
    operation_type: str
    category: str
    description: str
    amount: Decimal
    repair: str = ""
    employee: str = ""
    stable_key: tuple = ()


@dataclass(frozen=True)
class StockExportRow:
    date: date
    part: str
    movement_type: str
    quantity: int
    unit_cost: Decimal
    repair: str = ""
    supplier: str = ""
    stable_key: tuple = ()


def cash_export_rows(organization, start, end):
    rows = []
    repairs = RepairFinance.objects.filter(
        organization=organization, date__range=(start, end),
    ).select_related("employee", "crm_order")
    for item in repairs:
        order = getattr(item, "crm_order", None)
        rows.append(CashExportRow(
            item.date, "Доход от ремонта", "Ремонты", item.description,
            item.revenue, order.number if order else "", item.employee.name, (10, item.pk),
        ))
    for item in OtherIncome.objects.filter(organization=organization, date__range=(start, end)):
        rows.append(CashExportRow(
            item.date, "Дополнительный доход", "Дополнительные доходы",
            item.description, item.amount, stable_key=(20, item.pk),
        ))
    for item in Expense.objects.filter(
        organization=organization, category__organization=organization, date__range=(start, end),
    ).select_related("category"):
        rows.append(CashExportRow(
            item.date, "Расход", item.category.name, item.description,
            -item.amount, stable_key=(30, item.pk),
        ))
    for item in SalaryPayment.objects.filter(
        organization=organization, employee__organization=organization, date__range=(start, end),
    ).select_related("employee"):
        rows.append(CashExportRow(
            item.date, "Выплата зарплаты", "Зарплата", item.comment or "Выплата мастеру",
            -item.amount, employee=item.employee.name, stable_key=(40, item.pk),
        ))
    for item in SupplierPayment.objects.filter(
        organization=organization, supplier__organization=organization, date__range=(start, end),
    ).select_related("supplier", "receipt"):
        rows.append(CashExportRow(
            item.date, "Оплата поставщику", "Поставщики",
            item.comment or f"Оплата поставщику {item.supplier.name}", -item.amount,
            stable_key=(50, item.pk),
        ))
    return sorted(rows, key=lambda row: (row.date, row.stable_key))


def add_supplier_correction_sheet(response, organization, start, end):
    """Keep cash movements intact and explain accounting corrections separately."""
    from finance.models import Supplier
    from finance.supplier_ledger import supplier_ledger
    from tenancy.models import SupplierPaymentCorrection
    from tenancy.supplier_payment_correction_services import supplier_corrections_available

    workbook = load_workbook(BytesIO(response.content))
    sheet = workbook.create_sheet("Учётные корректировки")
    sheet.append(["TEHSFERA"])
    sheet.append([f"Исправления учётных записей оплат · {organization.name}"])
    sheet.append(["Период", f"{start:%d.%m.%Y} — {end:%d.%m.%Y}"])
    sheet.append(["Исправление учёта не является новым движением денежных средств."])
    sheet.append(["ID исходной оплаты", "Поставщик", "Дата оплаты", "Дата корректировки",
                  "Автор", "Причина", "Изменение учтённой оплаты", "Учтено после исправления"])
    header_row = sheet.max_row
    sheet["A1"].font = Font(bold=True, size=16)
    sheet["A2"].font = Font(bold=True, size=14)
    for cell in sheet[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1D4ED8")
        cell.alignment = Alignment(wrap_text=True)
    correction_total = Decimal("0.00")
    if supplier_corrections_available():
        balances = {}
        corrections = SupplierPaymentCorrection.objects.filter(
            organization=organization, payment__organization=organization,
            payment__supplier__organization=organization,
        ).select_related("payment__supplier", "author").order_by(
            "payment_id", "effective_date", "created_at", "pk",
        )
        for item in corrections:
            balances[item.payment_id] = balances.get(item.payment_id, item.payment.amount) + item.signed_delta
            if start <= item.effective_date <= end:
                sheet.append([
                    item.payment_id, item.payment.supplier.name, item.payment.date,
                    item.effective_date, item.author.get_full_name() or item.author.get_username(),
                    item.reason, item.signed_delta, balances[item.payment_id],
                ])
                correction_total += item.signed_delta
    movement_total = sum((
        -row.amount for row in cash_export_rows(organization, start, end)
        if row.operation_type == "Оплата поставщику"
    ), Decimal("0.00"))
    ledger_total = sum((
        supplier_ledger(supplier, start, end, organization=organization)["summary"]["paid"]
        for supplier in Supplier.objects.filter(organization=organization)
    ), Decimal("0.00"))
    sheet.append([])
    sheet.append(["Исходные оплаты в листе денежных движений", None, None, None, None, None,
                  movement_total])
    sheet.append(["Учётные корректировки за период", None, None, None, None, None,
                  correction_total])
    sheet.append(["Учтено оплат по сверке поставщиков", None, None, None, None, None,
                  ledger_total])
    sheet.append(["Итог учёта показан отдельно от денежных движений."])
    sheet.freeze_panes = f"A{header_row + 1}"
    for index, width in enumerate([20, 30, 17, 20, 26, 52, 29, 29], 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=header_row + 1):
        for column in (3, 4):
            row[column - 1].number_format = "DD.MM.YYYY"
        for column in (7, 8):
            row[column - 1].number_format = '#,##0.00 "BYN"'
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    response.content = workbook_bytes(workbook)
    return response


def stock_export_rows(organization, start, end, part_query="", supplier_id=None):
    rows = []
    from .models import StockReceiptCorrection
    from .stock_receipt_correction_services import receipt_corrections_available
    replacement_dates = {}
    if receipt_corrections_available():
        replacement_dates = dict((receipt_id, created_at.date()) for receipt_id, created_at in
                                 StockReceiptCorrection.objects.filter(organization=organization).values_list(
                                     "replacement_receipt_id", "created_at"))
    receipts = StockReceipt.objects.filter(
        organization=organization, supplier__organization=organization,
        part__organization=organization,
    ).select_related("part", "supplier")
    if replacement_dates:
        receipts = receipts.filter(Q(date__range=(start, end)) | Q(pk__in=replacement_dates))
    else:
        receipts = receipts.filter(date__range=(start, end))
    usages = CRMOrderPartUsage.objects.filter(
        order__organization=organization,
        part_item__receipt__organization=organization,
    ).select_related("order", "part_item__receipt__part", "part_item__receipt__supplier")
    returns = SupplierReturn.objects.filter(
        organization=organization, supplier__organization=organization,
        part_item__receipt__organization=organization, date__range=(start, end),
    ).select_related("part_item__receipt__part", "supplier")
    issues = WarehouseIssue.objects.filter(
        organization=organization, source_receipt__organization=organization,
        issue_date__range=(start, end),
    ).select_related("source_receipt__part", "source_receipt__supplier")
    if part_query:
        receipts = receipts.filter(part__name__icontains=part_query)
        usages = usages.filter(part_item__receipt__part__name__icontains=part_query)
        returns = returns.filter(part_item__receipt__part__name__icontains=part_query)
        issues = issues.filter(source_receipt__part__name__icontains=part_query)
    if supplier_id:
        receipts = receipts.filter(supplier_id=supplier_id)
        usages = usages.filter(part_item__receipt__supplier_id=supplier_id)
        returns = returns.filter(supplier_id=supplier_id)
        issues = issues.filter(source_receipt__supplier_id=supplier_id)
    for item in receipts:
        effective_date = replacement_dates.get(item.pk, item.date)
        if not start <= effective_date <= end:
            continue
        rows.append(StockExportRow(
            effective_date, item.part.name, "Приход", item.quantity, item.unit_cost,
            supplier=item.supplier.name, stable_key=(10, item.pk),
        ))
    if receipt_corrections_available():
        corrections = StockReceiptCorrection.objects.filter(
            organization=organization, original_receipt__organization=organization,
            created_at__date__range=(start, end),
        ).select_related("original_receipt__part", "original_receipt__supplier")
        if part_query:
            corrections = corrections.filter(original_receipt__part__name__icontains=part_query)
        if supplier_id:
            corrections = corrections.filter(original_receipt__supplier_id=supplier_id)
        for correction in corrections:
            original = correction.original_receipt
            rows.append(StockExportRow(
                correction.created_at.date(), correction.original_part_name, "Корректировка поступления",
                -original.quantity, original.unit_cost, supplier=correction.original_supplier_name,
                stable_key=(11, correction.pk),
            ))
    for item in usages:
        installed_date = item.installed_at.date()
        if start <= installed_date <= end:
            rows.append(StockExportRow(
                installed_date, item.part_item.receipt.part.name, "Установка", -1,
                item.unit_cost_snapshot, item.order.number, item.supplier_name_snapshot,
                (20, item.pk),
            ))
        if item.removed_at and start <= item.removed_at.date() <= end:
            rows.append(StockExportRow(
                item.removed_at.date(), item.part_item.receipt.part.name, "Возврат в склад", 1,
                item.unit_cost_snapshot, item.order.number, item.supplier_name_snapshot,
                (30, item.pk),
            ))
    for item in returns:
        rows.append(StockExportRow(
            item.date, item.part_item.receipt.part.name, "Корректировка: возврат поставщику", -1,
            item.part_item.unit_cost, supplier=item.supplier.name, stable_key=(40, item.pk),
        ))
    for item in issues:
        rows.append(StockExportRow(
            item.issue_date, item.part_name_snapshot, "Корректировка: выдача мастеру",
            -item.quantity, item.unit_cost_snapshot, supplier=item.supplier_name_snapshot,
            stable_key=(50, item.pk),
        ))
    return sorted(rows, key=lambda row: (row.date, row.stable_key))


def workbook_response(*, title, subtitle, period_text, headers, rows, widths, filename):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title[:31]
    sheet.append(["TEHSFERA"])
    sheet.append([subtitle])
    sheet.append(["Период", period_text])
    sheet.append([])
    sheet.append(headers)
    header_row = sheet.max_row
    for row in rows:
        sheet.append(row)
    sheet["A1"].font = Font(bold=True, size=16)
    sheet["A2"].font = Font(bold=True, size=14)
    for cell in sheet[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1D4ED8")
        cell.alignment = Alignment(wrap_text=True)
    sheet.freeze_panes = f"A{header_row + 1}"
    if rows:
        sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{header_row + len(rows)}"
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=header_row + 1):
        row[0].number_format = "DD.MM.YYYY"
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if isinstance(cell.value, Decimal):
                cell.number_format = '#,##0.00 "BYN"'
    response = HttpResponse(
        workbook_bytes(workbook),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
