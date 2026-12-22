"""Tenant financial writes; legacy finance endpoints keep their original services."""

from decimal import Decimal
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404

from finance.models import (
    DistributedExpense, Employee, Expense, ExpenseCategory, OtherIncome,
    PayrollPeriod, RepairFinance, SalaryPayment, money,
)
from finance.services import close_payroll_period, financial_summary

from .models import FinancialPermissionGrant, OrganizationMember
from .services import has_financial_permission


RECORD_FIELDS = {
    ExpenseCategory: frozenset(("name", "is_active", "sort_order")),
    Expense: frozenset(("date", "amount", "category_id", "description", "comment")),
    OtherIncome: frozenset(("date", "amount", "description", "comment")),
}


def require_finance(organization, user, member, code):
    if member is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied
    current = OrganizationMember.objects.filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        user__is_active=True, organization__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    if current.role == OrganizationMember.Role.OWNER:
        return current
    if current.role != OrganizationMember.Role.ADMIN or not has_financial_permission(member=current, code=code):
        raise PermissionDenied
    return current


def tenant_summary(organization, start, end):
    return financial_summary(start, end, organization=organization)


@transaction.atomic
def save_record(*, organization, user, member, model, values, pk=None):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    if model not in RECORD_FIELDS or set(values) - RECORD_FIELDS[model]:
        raise ValidationError("Недопустимая финансовая операция.")
    if pk is None:
        row = model(organization=organization)
    else:
        row = model.objects.select_for_update().filter(pk=pk, organization=organization).first()
        if row is None:
            raise Http404
    if model is Expense:
        category = ExpenseCategory.objects.filter(
            pk=values.get("category_id"), organization=organization,
        ).filter(Q(is_active=True) | Q(pk=row.category_id if row.pk else None)).first()
        if category is None:
            raise ValidationError("Выберите категорию этой мастерской.")
        row.category = category
    if model is Expense and "category_id" not in values and pk is None:
        raise ValidationError("Выберите категорию этой мастерской.")
    for field, value in values.items():
        if field != "category_id":
            setattr(row, field, value)
    row.organization = organization
    row.full_clean()
    row.save()
    return row


@transaction.atomic
def delete_record(*, organization, user, member, model, pk):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    if model not in (ExpenseCategory, Expense, OtherIncome):
        raise ValidationError("Недопустимая финансовая операция.")
    row = model.objects.select_for_update().filter(pk=pk, organization=organization).first()
    if row is None:
        raise Http404
    row.delete()


@transaction.atomic
def create_payroll_period(*, organization, user, member, start_date, end_date, comment=""):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_PAYROLL)
    if start_date > end_date:
        raise ValidationError("Конец периода не может быть раньше начала.")
    from .models import Organization
    Organization.objects.select_for_update().get(pk=organization.pk)
    existing = PayrollPeriod.objects.select_for_update().filter(
        organization=organization, start_date=start_date, end_date=end_date,
    ).first()
    if existing is not None:
        return existing, False
    if PayrollPeriod.objects.filter(organization=organization, status=PayrollPeriod.Status.OPEN).exists():
        raise ValidationError("В мастерской уже есть открытый расчётный период. Закройте его перед созданием следующего.")
    if PayrollPeriod.objects.filter(organization=organization, start_date__lte=end_date,
                                    end_date__gte=start_date).exists():
        raise ValidationError("Расчётный период пересекается с существующим периодом.")
    row = PayrollPeriod(organization=organization, start_date=start_date, end_date=end_date,
                        comment=(comment or "").strip())
    row.save()
    return row, True


@transaction.atomic
def close_tenant_payroll(*, organization, user, member, period_id):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_PAYROLL)
    period = PayrollPeriod.objects.select_for_update().filter(pk=period_id, organization=organization).first()
    if period is None:
        raise Http404
    if PayrollPeriod.objects.filter(organization=organization, status=PayrollPeriod.Status.OPEN,
                                    start_date__lt=period.start_date).exclude(pk=period.pk).exists():
        raise ValidationError("Сначала закройте более ранний открытый расчётный период.")
    from finance.models import DistributedExpense
    for expense in DistributedExpense.objects.filter(organization=organization):
        if (expense.category.organization_id != organization.pk
                or (expense.source_expense_id and expense.source_expense.organization_id != organization.pk)
                or expense.employees.exclude(organization=organization).exists()):
            raise ValidationError("Распределяемые расходы требуют сверки принадлежности.")
    # Tenant closing snapshots each repair's existing salary; it does not
    # create or recalculate a new salary liability.
    return close_payroll_period(period)


def open_payroll_period_conflict(organization):
    """Existing conflicting periods are retained for manual owner reconciliation."""
    rows = list(PayrollPeriod.objects.filter(
        organization=organization, status=PayrollPeriod.Status.OPEN,
    ).order_by("start_date", "pk").values("id", "start_date", "end_date"))
    return rows if len(rows) > 1 else []


def require_unambiguous_payroll(organization):
    rows = open_payroll_period_conflict(organization)
    if rows:
        dates = ", ".join(f"{row['start_date']:%d.%m.%Y}–{row['end_date']:%d.%m.%Y}" for row in rows)
        raise ValidationError(
            f"Несколько открытых расчётных периодов: {dates}. Итоговый долг и выплаты недоступны до сверки периодов."
        )


def payroll_debt(organization, employee):
    if employee.organization_id != organization.pk:
        raise Http404
    require_unambiguous_payroll(organization)
    from finance.services import payroll_balance
    from finance.models import PayrollPeriod
    period = PayrollPeriod.objects.filter(
        organization=organization, status=PayrollPeriod.Status.OPEN,
    ).order_by("-start_date", "-pk").first()
    balance = payroll_balance(employee, period)
    return money(balance["closed_accrued"] + balance["preliminary"]), money(balance["paid"]), money(balance["balance"])


def next_salary_payment_date(employee, today=None):
    """Informational schedule; it never creates or gates a payment."""
    from django.utils import timezone
    if not employee.pay_interval_days or not employee.pay_schedule_start:
        return None
    today = today or timezone.localdate()
    start = employee.pay_schedule_start
    days = employee.pay_interval_days
    elapsed = (today - start).days
    periods = max(1, (elapsed + days - 1) // days)
    return start + timedelta(days=periods * days)


@transaction.atomic
def pay_tenant_salary(*, organization, user, member, employee_id, amount, date, comment="", operation_key):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_PAYROLL)
    require_unambiguous_payroll(organization)
    employee = Employee.objects.select_for_update().filter(
        pk=employee_id, organization=organization, is_active=True, is_owner=False,
    ).first()
    if employee is None:
        raise Http404
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("Сумма выплаты должна быть положительной.")
    try:
        operation_key = UUID(str(operation_key))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValidationError("Некорректный ключ выплаты. Откройте форму заново.") from exc
    existing = SalaryPayment.objects.filter(organization=organization, operation_key=operation_key).first()
    if existing is not None:
        if existing.employee_id != employee.pk or existing.amount != amount or existing.date != date or existing.comment != (comment or "").strip():
            raise ValidationError("Ключ выплаты уже использован для другой операции.")
        return existing
    payment = SalaryPayment(
        organization=organization, employee=employee, amount=amount,
        date=date, comment=(comment or "").strip(), operation_key=operation_key,
    )
    payment.save()
    return payment


@transaction.atomic
def save_distributed_expense(*, organization, user, member, values, employee_ids, pk=None):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    if pk is None:
        row = DistributedExpense(organization=organization)
    else:
        row = DistributedExpense.objects.select_for_update().filter(
            pk=pk, organization=organization,
        ).first()
        if row is None:
            raise Http404
        if hasattr(row, "warehouse_issue"):
            raise ValidationError("Складскую выдачу нельзя изменять: её стоимость зафиксирована.")
    category = ExpenseCategory.objects.filter(
        pk=values.pop("category_id"), organization=organization,
    ).first()
    if category is None:
        raise ValidationError("Выберите категорию этой мастерской.")
    source_id = values.pop("source_expense_id", None)
    source = None
    if source_id:
        source = Expense.objects.filter(pk=source_id, organization=organization).first()
        if source is None:
            raise ValidationError("Связанный расход относится к другой мастерской.")
        if DistributedExpense.objects.exclude(pk=row.pk).filter(source_expense=source).exists():
            raise ValidationError("Этот расход уже распределяется.")
    employees = list(Employee.objects.filter(
        pk__in=employee_ids, organization=organization, is_active=True, is_owner=False,
    ))
    if len(employees) != len(set(employee_ids)):
        raise ValidationError("Выберите действующих мастеров этой мастерской.")
    row.category = category
    row.source_expense = source
    for field in ("name", "start_date", "total_cost", "periods_count", "comment", "is_active"):
        if field in values:
            setattr(row, field, values[field])
    row.organization = organization
    row.full_clean()
    row.save()
    row.employees.set(employees)
    return row


@transaction.atomic
def finish_distributed_expense(*, organization, user, member, pk, finished_at):
    require_finance(organization, user, member, FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    row = DistributedExpense.objects.select_for_update().filter(pk=pk, organization=organization).first()
    if row is None:
        raise Http404
    if row.is_active:
        row.is_active = False
        row.finished_at = finished_at
        row.save(update_fields=["is_active", "finished_at"])
    return row


def salary_position(balance):
    """Present the authoritative signed backend balance without client arithmetic."""
    balance = money(balance)
    if balance < 0:
        return {"kind": "advance", "label": "Аванс", "amount": str(-balance)}
    if balance > 0:
        return {"kind": "debt", "label": "Задолженность", "amount": str(balance)}
    return {"kind": "settled", "label": "Расчёты закрыты", "amount": "0.00"}
