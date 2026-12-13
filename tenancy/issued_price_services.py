"""Atomic, idempotent issued-price changes; cash and closed snapshots are immutable."""
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.http import Http404
from django.utils import timezone

from crm.models import CRMOrder, CRMEvent
from finance.models import IssuedPriceCorrection, PayrollCalculation, PayrollPeriod, RepairFinance, money
from .lifecycle_services import require_lifecycle_writer
from .models import OrganizationMember


@transaction.atomic
def correct_issued_price(*, organization, user, member, pk, new_price, expected_price, reason, operation_key,
                         _annulment=False, _new_part_cost=None):
    writer = require_lifecycle_writer(organization=organization, user=user, member=member, lock=True)
    if writer.role != OrganizationMember.Role.OWNER:
        raise PermissionDenied
    reason = (reason or "").strip()
    try:
        key = UUID(str(operation_key))
        price, expected = Decimal(str(new_price)), Decimal(str(expected_price))
        if not price.is_finite() or not expected.is_finite() or price < 0 or price > Decimal("9999999999.99") or price != money(price):
            raise ValueError
    except (ValueError, InvalidOperation, TypeError):
        raise ValidationError("Некорректная цена или ключ операции.")
    if not reason or len(reason) > 2000:
        raise ValidationError("Укажите причину корректировки (до 2000 символов).")
    order = CRMOrder.objects.select_for_update().filter(pk=pk, organization=organization).first()
    if order is None:
        raise Http404
    if hasattr(order, "annulment"):
        raise ValidationError("Аннулированный заказ нельзя корректировать.")
    prior = IssuedPriceCorrection.objects.filter(operation_key=key).first()
    if prior:
        if (prior.order_id, prior.actor_id, prior.new_price, prior.old_price, prior.reason) != (pk, user.pk, price, expected, reason):
            raise ValidationError("Ключ операции уже использован с другими данными.")
        return prior
    if not _annulment and (order.status != CRMOrder.Status.ISSUED or not order.issued_at or not order.finance_repair_id):
        raise ValidationError("Для корректировки требуется выданный заказ с финансовой записью.")
    repair = RepairFinance.objects.select_for_update().get(pk=order.finance_repair_id, organization=organization)
    if (not _annulment and order.final_price != expected) or repair.revenue != expected:
        raise ValidationError("Цена уже изменилась. Обновите форму.")
    # Lock periods in the same order used by period closing, before reading snapshots.
    periods = list(PayrollPeriod.objects.select_for_update().filter(organization=organization).order_by("pk"))
    payroll_date = timezone.localdate(order.issued_at) if order.issued_at else repair.date
    source_period = next((p for p in periods if p.start_date <= payroll_date <= p.end_date), None)
    new_cost = repair.part_cost if _new_part_cost is None else money(_new_part_cost)
    margin_change = price - expected - (new_cost - repair.part_cost)
    calculation = None
    target = None
    delta = Decimal("0.00")
    if order.issued_at and source_period and source_period.status == PayrollPeriod.Status.CLOSED and not repair.employee.is_owner:
        calculation = PayrollCalculation.objects.filter(period=source_period, employee=repair.employee).first()
        if calculation is None or not calculation.repair_snapshots.filter(repair=repair).exists():
            raise ValidationError("Исторический расчёт/процент не подтверждён. Требуется сверка владельцем.")
        target = max((p for p in periods if p.status == PayrollPeriod.Status.OPEN), key=lambda p: (p.start_date, p.pk), default=None)
        if target is None:
            raise ValidationError("Создайте открытый зарплатный период перед корректировкой.")
        previous = IssuedPriceCorrection.objects.filter(source_calculation=calculation)
        previous_margin = sum((c.margin_delta for c in previous), Decimal("0.00"))
        margin = calculation.repair_margin + previous_margin
        before = money(max(margin - calculation.distributed_costs, Decimal("0")) * calculation.percent / 100)
        after = money(max(margin + margin_change - calculation.distributed_costs, Decimal("0")) * calculation.percent / 100)
        delta = after - before
    repair.revenue = price
    repair.part_cost = new_cost
    repair.calculate()
    RepairFinance.objects.filter(pk=repair.pk).update(revenue=price, part_cost=new_cost, repair_margin=repair.repair_margin,
        master_salary=repair.master_salary, workshop_profit=repair.workshop_profit)
    CRMOrder.objects.filter(pk=order.pk).update(final_price=price)
    correction = IssuedPriceCorrection.objects.create(order=order, employee=repair.employee, actor=user,
        source_calculation=calculation, target_period=target, operation_key=key,
        old_price=expected, new_price=price, salary_delta=delta, margin_delta=margin_change, reason=reason)
    CRMEvent.objects.create(order=order, author=user, event_type=CRMEvent.Type.PRICE,
        description=f"Корректировка цены: {reason}. Поправка зарплаты: {delta} BYN. Операция {key}",
        old_value=str(expected), new_value=str(price))
    return correction
