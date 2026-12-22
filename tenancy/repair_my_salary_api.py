from .finance_services import salary_position
"""Read-only, tenant-scoped salary projection for an approved master."""

from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q, Sum
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from finance.models import PayrollCalculation, PayrollPeriod, RepairFinance, SalaryPayment, money
from finance.services import payroll_preview, resolve_period
from .finance_services import payroll_debt
from .models import Organization, OrganizationMember
from .repair_payroll_api import _page, _pagination, _period


def _employee(request):
    member = request.tenant.member
    if (request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR
            or not request.user.is_authenticated or member is None
            or member.role != OrganizationMember.Role.MASTER
            or member.status != OrganizationMember.Status.APPROVED
            or member.user_id != request.user.pk
            or member.organization_id != request.organization.pk
            or member.employee_id is None
            or member.employee.organization_id != request.organization.pk):
        raise PermissionDenied
    return member.employee


def _no_member_override(request):
    if any(key in request.GET for key in ("member_id", "employee_id", "user_id")):
        return JsonResponse({"error": "Сотрудник определяется по текущему пользователю."}, status=400)
    return None


@never_cache
@require_GET
def summary(request, slug):
    employee = _employee(request)
    override = _no_member_override(request)
    if override is not None:
        return override
    start, end, preset = resolve_period(request)
    calculations = PayrollCalculation.objects.filter(
        period__organization=request.organization, period__status=PayrollPeriod.Status.CLOSED,
        period__end_date__gte=start, period__start_date__lte=end, employee=employee,
    ).select_related("period").order_by("-period__end_date", "-pk")
    periods = PayrollPeriod.objects.filter(organization=request.organization).order_by("-start_date", "-pk")
    period_page, error = _page(request, "periods_page", periods, 10)
    if error is not None:
        return error
    payments = SalaryPayment.objects.filter(
        organization=request.organization, employee=employee,
    ).order_by("-date", "-pk")
    payment_page, error = _page(request, "payments_page", payments, 10)
    if error is not None:
        return error
    period_paid = payments.filter(date__range=(start, end)).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    period_accrued = RepairFinance.objects.filter(
        organization=request.organization, employee=employee,
    ).filter(Q(crm_order__isnull=True, date__range=(start, end))
             | Q(crm_order__organization=request.organization, crm_order__status="issued",
                 crm_order__issued_at__date__range=(start, end))).aggregate(total=Sum("master_salary"))["total"] or Decimal("0.00")
    total_accrued, total_paid, debt = payroll_debt(request.organization, employee)
    return JsonResponse({
        "employee_name": employee.name,
        "period_filter": {"preset": preset, "start": start.isoformat(), "end": end.isoformat()},
        "period_accrued": str(money(period_accrued)), "period_paid": str(money(period_paid)),
        "total_accrued": str(total_accrued), "total_paid": str(total_paid), "current_debt": str(debt), "settlement": salary_position(debt),
        "closed_calculations": [{"period": _period(row.period), "repairs_count": row.repairs_count,
                                 "salary_amount": str(row.salary_amount)} for row in calculations],
        "periods": {"items": [_period(row) for row in period_page.object_list],
                    "pagination": _pagination(period_page)},
        "payments": {"items": [{"date": row.date.isoformat(), "amount": str(row.amount),
                                  "comment": row.comment} for row in payment_page.object_list],
                     "pagination": _pagination(payment_page)},
        "payment_note": "Выплаты не закреплены за периодом; текущий долг рассчитан за всё время.",
    })


@never_cache
@require_GET
def period_detail(request, slug, period_pk):
    employee = _employee(request)
    override = _no_member_override(request)
    if override is not None:
        return override
    period = PayrollPeriod.objects.filter(pk=period_pk, organization=request.organization).first()
    if period is None:
        raise Http404
    if period.status == PayrollPeriod.Status.CLOSED:
        calculation = PayrollCalculation.objects.filter(period=period, employee=employee).first()
        if calculation is None:
            raise Http404
        rows = [{"date": row.repair_date.isoformat(), "description": row.description,
                 "salary_amount": str(row.final_salary_amount)}
                for row in calculation.repair_snapshots.order_by("repair_date", "pk")]
        amount = calculation.salary_amount
        source = "snapshot"
    else:
        try:
            preview = payroll_preview(period, employee)
        except ValidationError:
            return JsonResponse({"error": "Данные периода требуют сверки."}, status=409)
        from finance.services import preview_repair_breakdown
        rows = [{"date": row.repair_date.isoformat(), "description": row.description,
                 "salary_amount": str(row.final_salary_amount)} for row in preview_repair_breakdown(preview)]
        amount = preview["salary_amount"]
        source = "preview"
    page, error = _page(request, "repairs_page", rows, 10)
    if error is not None:
        return error
    return JsonResponse({"period": _period(period), "source": source,
                         "accrued": str(money(amount)),
                         "repairs": {"items": list(page.object_list), "pagination": _pagination(page)}})
