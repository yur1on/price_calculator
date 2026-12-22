"""Owner-controlled period boundaries; all previews use native payroll formulas."""
from datetime import date
from uuid import UUID
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from finance.models import (PayrollPeriod, PayrollPeriodChange, SalaryPayment,
    RepairFinance, IssuedPriceCorrection, Employee)
from finance.services import payroll_preview, payroll_settlement
from .lifecycle_services import require_lifecycle_writer
from .models import OrganizationMember, Organization


@transaction.atomic
def change_period(*, organization, user, member, pk, start, end, expected_start, expected_end,
                  operation_key, close=False, preview=False, expected_summary=None):
    # Match intake/quick-repair lock order: organization before membership.
    Organization.objects.select_for_update().get(pk=organization.pk)
    writer = require_lifecycle_writer(organization=organization, user=user, member=member, lock=True)
    if writer.role != OrganizationMember.Role.OWNER:
        raise PermissionDenied
    periods = list(PayrollPeriod.objects.select_for_update().filter(organization=organization).order_by("pk"))
    period = next((p for p in periods if p.pk == pk), None)
    if period is None: raise Http404
    try:
        start, end = date.fromisoformat(str(start)), date.fromisoformat(str(end))
        expected_start, expected_end = date.fromisoformat(str(expected_start)), date.fromisoformat(str(expected_end))
        key = UUID(str(operation_key))
    except (ValueError, TypeError):
        raise ValidationError("Проверьте даты и ключ операции.")
    action = "close" if close else "edit"
    prior = PayrollPeriodChange.objects.filter(operation_key=key).first()
    if prior:
        if (prior.period_id, prior.actor_id, prior.action, prior.old_start, prior.old_end, prior.new_start, prior.new_end) != (pk, user.pk, action, expected_start, expected_end, start, end):
            raise ValidationError("Ключ уже использован для другой операции.")
        return {"ok": True, "replayed": True}
    if period.status != PayrollPeriod.Status.OPEN:
        raise ValidationError("Закрытый период нельзя изменять.")
    if period.calculations.exists():
        raise ValidationError("Открытый период уже содержит сохранённые снимки. Требуется сверка перед изменением.")
    if (period.start_date, period.end_date) != (expected_start, expected_end):
        raise ValidationError("Период уже изменён. Обновите карточку.")
    if start > end: raise ValidationError("Дата окончания должна быть не раньше начала.")
    if close and any(other.pk != period.pk and other.status == PayrollPeriod.Status.OPEN
                     and other.start_date < period.start_date for other in periods):
        raise ValidationError("Сначала закройте более ранний открытый расчётный период.")
    if close and (end > timezone.localdate() or end > period.end_date or start != period.start_date):
        raise ValidationError("Фактическое окончание должно быть между началом периода и сегодняшней/плановой датой окончания.")
    for other in periods:
        if other.pk == pk: continue
        if start <= other.end_date and end >= other.start_date:
            raise ValidationError("Период пересекается с существующим периодом.")
        if (other.start_date < period.start_date and other.end_date >= start) or (other.start_date > period.start_date and other.start_date <= end):
            raise ValidationError("Нарушена хронология периодов.")
    corrections = list(IssuedPriceCorrection.objects.select_for_update().filter(target_period=period))
    if start != period.start_date:
        dates = (min(start, period.start_date), max(end, period.end_date))
        if (period.calculations.exists() or corrections or
            SalaryPayment.objects.filter(organization=organization, date__range=dates).exists() or
            RepairFinance.objects.filter(organization=organization).filter(Q(date__range=dates) | Q(crm_order__issued_at__date__range=dates)).exists()):
            raise ValidationError("Начало периода нельзя менять при наличии связанных операций.")
    moves = []
    for correction in corrections:
        effective = max(timezone.localdate(correction.created_at), period.start_date)
        if effective > end:
            target = next((p for p in periods if p.pk != pk and p.status == "open" and p.start_date <= effective <= p.end_date), None)
            moves.append((correction, target))
    old_start, old_end = period.start_date, period.end_date
    period.start_date, period.end_date = start, end
    rows = []
    for employee in Employee.objects.filter(organization=organization, is_active=True, is_owner=False):
        data = payroll_preview(period, employee)
        excluded = sum((c.salary_delta for c, _ in moves if c.employee_id == employee.pk), 0)
        accrued = data["salary_amount"] - excluded
        settlement = payroll_settlement(period, employee, accrued)
        rows.append({"employee": employee.name, "accrued": str(accrued), "distributed": str(data["distributed_costs"]),
            "adjustments": str(data.get("salary_adjustment", 0) - excluded),
            "paid": str(settlement["period_paid"]), "balance": str(settlement["closing_balance"])})
    result = {"ok": True, "preview": preview, "start_date": str(start), "planned_end": str(old_end), "actual_end": str(end), "employees": rows}
    if preview: return result
    if close and expected_summary != rows:
        raise ValidationError("Расчёт изменился или не подтверждён. Повторите предварительный расчёт.")
    period.save(update_fields=["start_date", "end_date"])
    for correction, target in moves:
        IssuedPriceCorrection.objects.filter(pk=correction.pk).update(target_period=target)
    if close:
        from .finance_services import close_tenant_payroll
        close_tenant_payroll(organization=organization, user=user, member=member, period_id=pk)
    PayrollPeriodChange.objects.create(period=period, actor=user, operation_key=key, action=action,
        old_start=old_start, old_end=old_end, new_start=start, new_end=end,
        details={"corrections_moved": [{"id": c.pk, "to_period": p.pk if p else None} for c, p in moves]})
    return result
