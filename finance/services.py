from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError
from django.db.models import Case, Count, DateField, DecimalField, ExpressionWrapper, F, Q, Sum, When
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from .models import (
    Employee, Expense, ExpenseCategory, OtherIncome, PartItem, RepairFinance, SalaryPayment,
    StockReceipt, Supplier, SupplierPayment, WarrantyClaim, money,
    DistributedExpense, DistributedExpenseAllocation, PayrollCalculation, PayrollPeriod,
    PayrollRepairSnapshot, WarehouseIssue,
)


ZERO = Decimal("0.00")


@transaction.atomic
def issue_stock_to_employee(
    *, part_item, employee, quantity, issue_date, periods_count, comment="", actor=None,
):
    """Issue concrete items from one receipt and fund payroll distribution once."""
    locked_item = (
        PartItem.objects.select_for_update()
        .select_related("receipt__part", "receipt__supplier")
        .get(pk=part_item.pk)
    )
    if locked_item.status != PartItem.Status.IN_STOCK:
        raise ValidationError("Выбранный экземпляр уже отсутствует на складе.")
    if not employee.is_active or employee.is_owner:
        raise ValidationError("Выберите активного мастера.")
    quantity = int(quantity)
    periods_count = int(periods_count)
    if quantity < 1 or periods_count < 1:
        raise ValidationError("Количество и число периодов должны быть больше нуля.")

    candidates = list(
        PartItem.objects.select_for_update()
        .filter(receipt_id=locked_item.receipt_id, status=PartItem.Status.IN_STOCK)
        .order_by("pk")
    )
    if len(candidates) < quantity:
        raise ValidationError(f"В выбранной партии доступно только {len(candidates)} шт.")
    selected = [locked_item] + [item for item in candidates if item.pk != locked_item.pk]
    selected = selected[:quantity]

    category, _ = ExpenseCategory.objects.get_or_create(name="Складские материалы")
    unit_cost = money(locked_item.receipt.unit_cost)
    total_cost = money(unit_cost * quantity)
    part_name = str(locked_item.receipt.part)
    distribution = DistributedExpense.objects.create(
        name=f"{part_name} — выдача мастеру {employee.name}",
        category=category,
        start_date=issue_date,
        total_cost=total_cost,
        periods_count=periods_count,
        comment=comment,
    )
    distribution.employees.add(employee)
    issue = WarehouseIssue.objects.create(
        employee=employee,
        source_receipt=locked_item.receipt,
        distributed_expense=distribution,
        issue_date=issue_date,
        quantity=quantity,
        part_name_snapshot=part_name,
        supplier_name_snapshot=locked_item.receipt.supplier.name,
        unit_cost_snapshot=unit_cost,
        total_cost_snapshot=total_cost,
        comment=comment,
        created_by=actor if getattr(actor, "is_authenticated", False) else None,
    )
    PartItem.objects.filter(pk__in=[item.pk for item in selected]).update(
        status=PartItem.Status.WRITTEN_OFF,
        warehouse_issue=issue,
    )
    return issue


def resolve_period(request):
    today = timezone.localdate()
    preset = request.GET.get("period", "month")
    if preset == "today":
        start = end = today
    elif preset == "yesterday":
        start = end = today - timedelta(days=1)
    elif preset == "week":
        start, end = today - timedelta(days=today.weekday()), today
    elif preset == "last_month":
        end = today.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
    elif preset == "year":
        start, end = today.replace(month=1, day=1), today
    elif preset == "custom":
        try:
            start = date.fromisoformat(request.GET.get("from", ""))
            end = date.fromisoformat(request.GET.get("to", ""))
        except ValueError:
            start, end, preset = today.replace(day=1), today, "month"
    else:
        start, end, preset = today.replace(day=1), today, "month"
    if start > end:
        start, end = end, start
    return start, end, preset


def financial_summary(start, end, organization=None):
    repairs = RepairFinance.objects.filter(date__range=(start, end))
    expenses_qs = Expense.objects.filter(date__range=(start, end))
    income_qs = OtherIncome.objects.filter(date__range=(start, end))
    if organization is not None:
        repairs = repairs.filter(organization=organization)
        expenses_qs = expenses_qs.filter(organization=organization)
        income_qs = income_qs.filter(organization=organization)
    repair_totals = repairs.aggregate(
        revenue=Coalesce(Sum("revenue"), ZERO),
        parts=Coalesce(Sum("part_cost"), ZERO),
        margin=Coalesce(Sum("repair_margin"), ZERO),
        salary=Coalesce(Sum("master_salary"), ZERO),
        repair_profit=Coalesce(Sum("workshop_profit"), ZERO),
    )
    expenses = expenses_qs.aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    other_income = income_qs.aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    return {
        **{key: money(value) for key, value in repair_totals.items()},
        "expenses": money(expenses),
        "other_income": money(other_income),
        "net_profit": money(repair_totals["repair_profit"] + other_income - expenses),
    }


def employee_rows(start, end, employee=None, organization=None):
    employees = Employee.objects.all()
    if organization is not None:
        employees = employees.filter(organization=organization)
    if employee:
        employees = employees.filter(pk=employee.pk)
    rows = []
    for person in employees:
        repairs = person.repairs.filter(date__range=(start, end))
        totals = repairs.aggregate(
            repairs_count=Count("id"), revenue=Coalesce(Sum("revenue"), ZERO),
            parts=Coalesce(Sum("part_cost"), ZERO), margin=Coalesce(Sum("repair_margin"), ZERO),
            salary=Coalesce(Sum("master_salary"), ZERO), profit=Coalesce(Sum("workshop_profit"), ZERO),
        )
        paid = person.salary_payments.filter(date__range=(start, end)).aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
        difference = money(totals["salary"] - paid)
        totals.update(employee=person, paid=money(paid), date_difference=difference, debt=difference)
        rows.append(totals)
    return rows


def payroll_settlement(period, employee, salary_amount):
    """Date-allocated payments and carry-forward, without modifying snapshots.

    Payments in gaps between periods enter the next period's opening balance.
    A closed period's ending balance remains an as-of-period-end figure even
    when a later payment settles its debt.
    """
    prior_accrued = PayrollCalculation.objects.filter(
        employee=employee, period__status=PayrollPeriod.Status.CLOSED,
        period__end_date__lt=period.start_date,
    ).aggregate(v=Coalesce(Sum("salary_amount"), ZERO))["v"]
    prior_paid = SalaryPayment.objects.filter(
        employee=employee, date__lt=period.start_date,
    ).aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    payments = list(SalaryPayment.objects.filter(
        employee=employee, date__range=(period.start_date, period.end_date),
    ).order_by("date", "created_at", "pk"))
    paid = money(sum((payment.amount for payment in payments), ZERO))
    opening = money(prior_accrued - prior_paid)
    return {
        "opening_balance": opening,
        "period_paid": paid,
        "closing_balance": money(opening + salary_amount - paid),
        "payments": payments,
        "opening_unknown": (
            _unaccounted_repairs_before(employee, period.start_date)
            or PayrollPeriod.objects.filter(
                status=PayrollPeriod.Status.OPEN, start_date__lt=period.start_date,
            ).exists()
        ),
    }


def _unaccounted_repairs_before(employee, cutoff):
    """Flag historical work not represented by any closed payroll snapshot."""
    return RepairFinance.objects.filter(employee=employee).annotate(
        effective_date=Case(
            When(crm_order__isnull=False, then=TruncDate("crm_order__issued_at")),
            default=F("date"), output_field=DateField(),
        )
    ).filter(effective_date__lt=cutoff).exclude(
        payroll_snapshots__calculation__period__status=PayrollPeriod.Status.CLOSED,
    ).exists()


def payroll_balance(employee, open_period=None, preliminary_amount=None):
    """Current recorded balance: closed accruals + one open preview − payments.

    RepairFinance.master_salary is intentionally excluded: it is date-range
    statistics, not the authoritative payroll accrual after distributions.
    """
    closed = PayrollCalculation.objects.filter(
        employee=employee, period__status=PayrollPeriod.Status.CLOSED,
    ).aggregate(v=Coalesce(Sum("salary_amount"), ZERO))["v"]
    if open_period and open_period.status != PayrollPeriod.Status.OPEN:
        open_period = None
        preliminary_amount = None
    preliminary = (
        preliminary_amount if preliminary_amount is not None
        else payroll_preview(open_period, employee)["salary_amount"] if open_period else ZERO
    )
    from .models import IssuedPriceCorrection
    pending = IssuedPriceCorrection.objects.filter(employee=employee, target_period__isnull=True)
    if open_period:
        pending = pending.exclude(created_at__date__range=(open_period.start_date, open_period.end_date))
    preliminary = money(preliminary + (pending.aggregate(v=Sum("salary_delta"))["v"] or ZERO))
    paid = SalaryPayment.objects.filter(employee=employee).aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    cutoff = open_period.start_date if open_period else timezone.localdate() + timedelta(days=1)
    uncovered_repairs = _unaccounted_repairs_before(employee, cutoff)
    if open_period:
        uncovered_repairs = uncovered_repairs or PayrollPeriod.objects.filter(
            status=PayrollPeriod.Status.OPEN,
        ).exclude(pk=open_period.pk).exists()
    return {
        "closed_accrued": money(closed), "preliminary": money(preliminary),
        "paid": money(paid), "balance": money(closed + preliminary - paid),
        "opening_unknown": uncovered_repairs,
    }


def monthly_chart(year):
    result = []
    for month in range(1, 13):
        start = date(year, month, 1)
        end = date(year, month, monthrange(year, month)[1])
        summary = financial_summary(start, end)
        result.append({"month": start.strftime("%b"), **summary})
    return result


def stock_summary(start, end):
    stock = PartItem.objects.filter(status=PartItem.Status.IN_STOCK)
    stock_value = stock.aggregate(v=Coalesce(Sum("receipt__unit_cost"), ZERO))["v"]
    purchase_expression = ExpressionWrapper(F("quantity") * F("unit_cost"), output_field=DecimalField(max_digits=14, decimal_places=2))
    purchased = StockReceipt.objects.filter(date__range=(start, end)).aggregate(v=Coalesce(Sum(purchase_expression), ZERO))["v"]
    all_received = StockReceipt.objects.aggregate(v=Coalesce(Sum(purchase_expression), ZERO))["v"]
    paid = SupplierPayment.objects.aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    from .supplier_ledger import supplier_ledger
    supplier_credits = sum((supplier_ledger(supplier)["summary"]["credits_total"] for supplier in Supplier.objects.all()), ZERO)
    net_supplier_balance = money(paid + supplier_credits - all_received)
    return {
        "stock_count": stock.count(), "stock_value": money(stock_value), "purchased": money(purchased),
        "supplier_balance": net_supplier_balance,
        "supplier_debt": money(max(all_received - paid - supplier_credits, ZERO)),
        "supplier_credit": money(max(paid + supplier_credits - all_received, ZERO)),
        "open_warranties": WarrantyClaim.objects.exclude(status=WarrantyClaim.Status.CLOSED).count(),
    }


def supplier_summary(supplier, start, end):
    from .supplier_ledger import supplier_ledger
    receipts = supplier.receipts.filter(date__range=(start, end))
    items = PartItem.objects.filter(receipt__in=receipts)
    received_value = sum((receipt.total_cost for receipt in receipts), ZERO)
    paid_period = supplier.payments.filter(date__range=(start, end)).aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    all_received = sum((receipt.total_cost for receipt in supplier.receipts.all()), ZERO)
    all_paid = supplier.payments.aggregate(v=Coalesce(Sum("amount"), ZERO))["v"]
    claims = WarrantyClaim.objects.filter(part_item__receipt__supplier=supplier, opened_at__range=(start, end))
    ledger = supplier_ledger(supplier, start, end)
    credits = supplier_ledger(supplier)["summary"]["credits_total"]
    balance = money(all_paid + credits - all_received)
    return {
        "received_count": items.count(), "received_value": money(received_value),
        "installed": items.filter(status=PartItem.Status.INSTALLED).count(),
        "in_stock": items.filter(status=PartItem.Status.IN_STOCK).count(),
        "warranties": claims.count(), "approved": claims.filter(status=WarrantyClaim.Status.APPROVED).count(),
        "rejected": claims.filter(status=WarrantyClaim.Status.REJECTED).count(),
        "pending": claims.exclude(status__in=[WarrantyClaim.Status.APPROVED, WarrantyClaim.Status.REJECTED, WarrantyClaim.Status.CLOSED]).count(),
        "paid_period": money(paid_period), "paid": money(all_paid), "balance": balance,
        "debt": money(max(all_received - all_paid - credits, ZERO)),
        "credit": money(max(all_paid + credits - all_received, ZERO)),
        "returns": ledger["summary"]["credits_total"],
    }


def payroll_repairs_for_period(period, employee):
    """Return payroll-eligible repairs with their effective payroll date.

    Standalone finance repairs keep the historical date-based behaviour.  A
    CRM-linked repair becomes eligible only after the device is actually
    issued, and belongs to the period of that immutable issue timestamp.
    """
    return (
        employee.repairs.select_related("crm_order")
        .annotate(
            payroll_date=Case(
                When(crm_order__isnull=False, then=TruncDate("crm_order__issued_at")),
                default=F("date"),
                output_field=DateField(),
            )
        )
        .filter(
            Q(crm_order__isnull=True, date__range=(period.start_date, period.end_date))
            | Q(
                crm_order__status="issued",
                crm_order__issued_at__date__range=(period.start_date, period.end_date),
            )
        )
        .order_by("payroll_date", "created_at", "pk")
    )


def payroll_preview(period, employee):
    repairs = payroll_repairs_for_period(period, employee)
    totals = repairs.aggregate(
        repairs_count=Count("id"), revenue=Coalesce(Sum("revenue"), ZERO),
        direct_costs=Coalesce(Sum("part_cost"), ZERO), repair_margin=Coalesce(Sum("repair_margin"), ZERO),
    )
    distributions = []
    for expense in DistributedExpense.objects.filter(
        is_active=True, start_date__lte=period.end_date, employees=employee,
    ).prefetch_related("employees"):
        if expense.used_periods >= expense.periods_count or expense.remaining_amount <= 0:
            continue
        employee_ids = sorted(expense.employees.values_list("pk", flat=True))
        employee_count = max(len(employee_ids), 1)
        period_total = expense.remaining_amount if expense.used_periods == expense.periods_count - 1 else min(expense.per_period_amount, expense.remaining_amount)
        cents, remainder = divmod(int(money(period_total) * 100), employee_count)
        position = employee_ids.index(employee.pk)
        amount = money(Decimal(cents + (position < remainder)) / Decimal("100"))
        part_number = expense.used_periods + 1
        accounted_after = money(expense.distributed_amount + period_total)
        distributions.append({
            "expense": expense, "amount": amount, "period_total": period_total,
            "total_cost_snapshot": money(expense.total_cost), "part_number": part_number,
            "parts_count": expense.periods_count, "accounted_after": accounted_after,
            "remaining_after": money(max(Decimal(expense.total_cost) - accounted_after, ZERO)),
            "progress_percent": min(round(part_number / expense.periods_count * 100), 100),
        })
    distributed = money(sum((row["amount"] for row in distributions), ZERO))
    base = money(max(totals["repair_margin"] - distributed, ZERO))
    percent = Decimal("0.00") if employee.is_owner else Decimal(employee.default_percent)
    repair_rows = []
    for repair in repairs:
        repair_rows.append({
            "repair": repair, "repair_date": repair.payroll_date, "description": repair.description,
            "revenue": repair.revenue, "parts_cost": repair.part_cost,
            "other_direct_costs": ZERO, "direct_costs": repair.part_cost,
            "salary_base": repair.repair_margin, "percent": repair.master_percent,
            "salary_amount": repair.master_salary,
        })
    from .models import IssuedPriceCorrection
    correction = IssuedPriceCorrection.objects.filter(employee=employee).filter(
        Q(target_period=period) | Q(target_period__isnull=True, created_at__date__range=(period.start_date, period.end_date))
    ).aggregate(v=Sum("salary_delta"))["v"] or ZERO
    return {**totals, "repairs": repair_rows, "distributions": distributions, "distributed_costs": distributed,
            "salary_adjustment": money(correction),
            "salary_base": base, "percent": percent, "salary_amount": money(base * percent / Decimal("100") + correction)}


def _proportional_snapshot_amounts(total, rows, weight_key):
    """Split a closed-period amount into immutable, cent-accurate repair rows."""
    total = money(total)
    weights = [max(Decimal(row[weight_key] or 0), ZERO) for row in rows]
    total_weight = sum(weights, ZERO)
    if not rows or not total_weight:
        return [ZERO for _ in rows]

    amounts, assigned = [], ZERO
    last_positive = max(index for index, weight in enumerate(weights) if weight > ZERO)
    for index, weight in enumerate(weights):
        remaining = money(total - assigned)
        if weight == ZERO:
            amount = ZERO
        elif index == last_positive:
            amount = remaining
        else:
            amount = min(money(total * weight / total_weight), remaining)
        assigned += amount
        amounts.append(amount)
    return amounts


def _closed_snapshot_rows(data):
    """Return snapshot payloads without changing the authoritative payroll formula.

    ``PayrollCalculation.salary_amount`` remains the period's source of truth.
    The extra amounts make its repair-level explanation stable after closing.
    """
    rows = sorted(data["repairs"], key=lambda row: (row["repair_date"], row["repair"].pk))
    expense_shares = _proportional_snapshot_amounts(data["distributed_costs"], rows, "salary_base")
    net_weights = [max(Decimal(row["salary_base"] or 0) - expense_share, ZERO)
                   for row, expense_share in zip(rows, expense_shares)]
    final_weights = net_weights if sum(net_weights, ZERO) else [
        max(Decimal(row["salary_base"] or 0), ZERO) for row in rows
    ]
    final_rows = [dict(row, allocation_weight=weight) for row, weight in zip(rows, final_weights)]
    final_amounts = _proportional_snapshot_amounts(data["salary_amount"], final_rows, "allocation_weight")

    return [
        PayrollRepairSnapshot(
            calculation=None, repair=row["repair"], repair_date=row["repair_date"],
            description=row["description"], revenue=row["revenue"], parts_cost=row["parts_cost"],
            other_direct_costs=row["other_direct_costs"], salary_base=row["salary_base"],
            percent=row["percent"], salary_amount=row["salary_amount"],
            distributed_cost_share=expense_share, final_salary_amount=final_amount,
        )
        for row, expense_share, final_amount in zip(rows, expense_shares, final_amounts)
    ]


def preview_repair_breakdown(preview):
    """Use the same expense and correction allocation as immutable close snapshots."""
    return _closed_snapshot_rows(preview)


@transaction.atomic
def close_payroll_period(period):
    period = PayrollPeriod.objects.select_for_update().get(pk=period.pk)
    if period.status == PayrollPeriod.Status.CLOSED:
        return list(period.calculations.all())
    if timezone.localdate() < period.end_date:
        raise ValidationError("Расчётный период можно закрыть только после даты его окончания.")
    from .models import IssuedPriceCorrection
    IssuedPriceCorrection.objects.filter(target_period__isnull=True,
        employee__organization_id=period.organization_id,
        created_at__date__range=(period.start_date, period.end_date)).update(target_period=period)
    calculations = []
    employees = Employee.objects.filter(is_active=True, is_owner=False)
    if period.organization_id:
        employees = employees.filter(organization_id=period.organization_id)
    previews = [(employee, payroll_preview(period, employee)) for employee in employees]
    for employee, data in previews:
        calc = PayrollCalculation.objects.create(
            period=period, employee=employee, repairs_count=data["repairs_count"],
            revenue=data["revenue"], direct_costs=data["direct_costs"], repair_margin=data["repair_margin"],
            distributed_costs=data["distributed_costs"], salary_base=data["salary_base"],
            percent=data["percent"], salary_amount=data["salary_amount"],
        )
        for row in data["distributions"]:
            DistributedExpenseAllocation.objects.create(
                calculation=calc, distributed_expense=row["expense"], amount=row["amount"],
                name_snapshot=row["expense"].name,
                total_cost_snapshot=row["total_cost_snapshot"], part_number=row["part_number"],
                parts_count=row["parts_count"], accounted_after=row["accounted_after"],
                remaining_after=row["remaining_after"],
            )
        snapshots = _closed_snapshot_rows(data)
        for snapshot in snapshots:
            snapshot.calculation = calc
        PayrollRepairSnapshot.objects.bulk_create(snapshots)
        calculations.append(calc)
    period.status = PayrollPeriod.Status.CLOSED
    period.calculated_at = timezone.now()
    PayrollPeriod.objects.filter(pk=period.pk).update(status=period.status, calculated_at=period.calculated_at)
    expenses = DistributedExpense.objects.filter(is_active=True)
    if period.organization_id:
        expenses = expenses.filter(organization_id=period.organization_id)
    for expense in expenses:
        if expense.used_periods >= expense.periods_count or expense.remaining_amount <= 0:
            DistributedExpense.objects.filter(pk=expense.pk).update(is_active=False, finished_at=period.end_date)
    return calculations
