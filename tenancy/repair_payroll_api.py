from .finance_services import salary_position
"""Tenant payroll projection and guarded period actions."""

import hashlib
import json
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import EmptyPage, Paginator
from django.http import Http404, JsonResponse
from django.db.models import Sum, Q
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from finance.forms import PayrollPeriodForm, SalaryPaymentForm
from finance.models import Employee, PayrollCalculation, PayrollPeriod, SalaryPayment, money, IssuedPriceCorrection
from finance.services import payroll_preview
from .finance_services import (close_tenant_payroll, create_payroll_period,
                               next_salary_payment_date, pay_tenant_salary,
                               payroll_debt, require_finance, open_payroll_period_conflict)
from .models import (FinancialPermissionGrant, Organization,
                     RepairPayrollPeriodCreationOperation)
from .models import OrganizationMember

SALT = "repair-react-payroll-period-v1"
PAYMENT_SALT = "repair-react-salary-payment-v1"


def _access(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    try:
        require_finance(request.organization, request.user, request.tenant.member,
                        FinancialPermissionGrant.Code.VIEW_ALL_PAYROLL)
    except PermissionDenied:
        require_finance(request.organization, request.user, request.tenant.member,
                        FinancialPermissionGrant.Code.MANAGE_PAYROLL)


def _manage(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.MANAGE_PAYROLL)


def payroll_creation_available():
    with connection.cursor() as cursor:
        return RepairPayrollPeriodCreationOperation._meta.db_table in connection.introspection.table_names(cursor)


def _payment_key(request):
    try:
        payload = signing.loads(request.POST.get("token", ""), salt=PAYMENT_SALT)
        if not isinstance(payload, dict) or payload.get("organization") != request.organization.pk or payload.get("user") != request.user.pk:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
        raise ValidationError("Ключ выплаты недействителен. Откройте форму снова.")


def _payment_employees(organization):
    return Employee.objects.filter(
        organization=organization, is_active=True, is_owner=False,
    ).distinct().order_by("name", "pk")


@never_cache
@require_GET
def payment_options(request, slug):
    _manage(request)
    today = timezone.now().astimezone(ZoneInfo(request.organization.time_zone)).date()
    employees = [{"id": row.pk, "name": row.name, "debt": str(payroll_debt(request.organization, row)[2]), "settlement": salary_position(payroll_debt(request.organization, row)[2])}
                 for row in _payment_employees(request.organization)]
    token = signing.dumps({"organization": request.organization.pk, "user": request.user.pk,
                           "key": str(uuid4())}, salt=PAYMENT_SALT)
    return JsonResponse({"token": token, "today": today.isoformat(), "employees": employees})


@never_cache
@require_POST
def create_payment(request, slug):
    _manage(request)
    if set(request.POST) - {"employee", "date", "amount", "comment", "token"} or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _payment_key(request)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    data = request.POST.copy()
    data["operation_key"] = str(key)
    form = SalaryPaymentForm(data)
    form.fields["employee"].queryset = _payment_employees(request.organization)
    if not form.is_valid():
        return JsonResponse({"errors": {name: [str(v) for v in values] for name, values in form.errors.items()}}, status=400)
    values = form.cleaned_data
    try:
        payment = pay_tenant_salary(
            organization=request.organization, user=request.user, member=request.tenant.member,
            employee_id=values["employee"].pk, amount=values["amount"], date=values["date"],
            comment=values.get("comment", ""), operation_key=key)
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    _, paid, debt = payroll_debt(request.organization, payment.employee)
    return JsonResponse({"payment": {"id": payment.pk, "employee_id": payment.employee_id,
        "date": payment.date.isoformat(), "amount": str(payment.amount), "comment": payment.comment},
        "total_paid": str(paid), "current_debt": str(debt), "settlement": salary_position(debt)})


def _operation_key(request):
    try:
        payload = signing.loads(request.POST.get("token", ""), salt=SALT)
        if not isinstance(payload, dict) or payload.get("organization") != request.organization.pk or payload.get("user") != request.user.pk:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
        raise ValidationError("Ключ формы недействителен. Откройте форму снова.")


@never_cache
@require_GET
def creation_options(request, slug):
    _manage(request)
    if not payroll_creation_available():
        return JsonResponse({"error": "Создание периодов станет доступно после обновления схемы."}, status=503)
    token = signing.dumps({"organization": request.organization.pk, "user": request.user.pk,
                           "key": str(uuid4())}, salt=SALT)
    return JsonResponse({"token": token})


@never_cache
@require_POST
def create_period(request, slug):
    _manage(request)
    if not payroll_creation_available():
        return JsonResponse({"error": "Создание периодов станет доступно после обновления схемы."}, status=503)
    if set(request.POST) - {"start_date", "end_date", "comment", "token"} or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _operation_key(request)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    form = PayrollPeriodForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": {name: [str(v) for v in values] for name, values in form.errors.items()}}, status=400)
    values = form.cleaned_data
    canonical = {"start_date": values["start_date"].isoformat(), "end_date": values["end_date"].isoformat(),
                 "comment": (values.get("comment") or "").strip()}
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False,
                                       separators=(",", ":")).encode()).hexdigest()
    try:
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=request.organization.pk)
            previous = RepairPayrollPeriodCreationOperation.objects.filter(
                organization=request.organization, operation_key=key).select_related("period").first()
            if previous:
                if previous.author_id != request.user.pk or previous.request_digest != digest:
                    return JsonResponse({"error": "Ключ операции уже использован для других данных."}, status=409)
                if previous.period.organization_id != request.organization.pk:
                    raise Http404
                return JsonResponse({"period": _period(previous.period), "created": False})
            period, created = create_payroll_period(
                organization=request.organization, user=request.user, member=request.tenant.member,
                start_date=values["start_date"], end_date=values["end_date"], comment=canonical["comment"])
            if not created:
                return JsonResponse({"error": "Такой расчётный период уже существует."}, status=409)
            RepairPayrollPeriodCreationOperation.objects.create(
                organization=request.organization, operation_key=key, author=request.user,
                request_digest=digest, period=period)
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Период уже создан или пересекается с другим. Обновите список."}, status=409)
    return JsonResponse({"period": _period(period), "created": True}, status=201)


@never_cache
@require_POST
def close_period(request, slug, period_pk):
    _manage(request)
    if request.POST.get("operation_key"):
        return period_change(request, slug, period_pk, closing=True)
    if request.POST:
        return JsonResponse({"error": "Неизвестные поля формы."}, status=400)
    try:
        close_tenant_payroll(organization=request.organization, user=request.user,
                             member=request.tenant.member, period_id=period_pk)
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    period = PayrollPeriod.objects.get(pk=period_pk, organization=request.organization)
    return JsonResponse({"period": _period(period)})


@never_cache
@require_POST
def period_change(request, slug, period_pk, closing=False):
    from .payroll_period_services import change_period
    allowed = {"start_date", "end_date", "expected_start", "expected_end", "operation_key", "preview", "confirmed", "preview_token"}
    if set(request.POST) - allowed or any(len(request.POST.getlist(k)) != 1 for k in request.POST):
        return JsonResponse({"error": "Неизвестные или повторяющиеся поля."}, status=400)
    preview = request.POST.get("preview") == "1"
    if closing and not preview and request.POST.get("confirmed") != "1":
        return JsonResponse({"error": "Подтвердите закрытие периода."}, status=400)
    try:
        summary = None
        if closing and not preview:
            try:
                signed = signing.loads(request.POST.get("preview_token", ""), salt="payroll-close-preview", max_age=1800)
                if (signed["organization"] != request.organization.pk or signed["user"] != request.user.pk or signed["period"] != period_pk
                    or signed["start"] != request.POST.get("start_date") or signed["end"] != request.POST.get("end_date")):
                    raise ValueError
                summary = signed["employees"]
            except (signing.BadSignature, KeyError, ValueError, TypeError):
                raise ValidationError("Повторите предварительный расчёт закрытия.")
        data = change_period(organization=request.organization, user=request.user, member=request.tenant.member,
            pk=period_pk, start=request.POST.get("start_date"), end=request.POST.get("end_date"),
            expected_start=request.POST.get("expected_start"), expected_end=request.POST.get("expected_end"),
            operation_key=request.POST.get("operation_key"), close=closing, preview=preview, expected_summary=summary)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=422)
    if preview:
        data["preview_token"] = signing.dumps({"organization": request.organization.pk, "user": request.user.pk,
            "period": period_pk, "start": request.POST.get("start_date"), "end": request.POST.get("end_date"), "employees": data["employees"]}, salt="payroll-close-preview")
    return JsonResponse(data)


def _page(request, name, rows, size=15):
    raw = request.GET.get(name, "1")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 9 or int(raw) < 1:
        return None, JsonResponse({"error": "Некорректный номер страницы."}, status=400)
    paginator = Paginator(rows, size)
    try:
        page = paginator.page(int(raw))
    except EmptyPage:
        return None, JsonResponse({"error": "Страница не найдена."}, status=400)
    return page, None


def _pagination(page):
    return {"page": page.number, "total": page.paginator.count,
            "total_pages": page.paginator.num_pages, "has_next": page.has_next(),
            "has_previous": page.has_previous()}


def _period(row):
    return {"id": row.pk, "start_date": row.start_date.isoformat(),
            "end_date": row.end_date.isoformat(), "status": row.status,
            "status_label": row.get_status_display(),
            "calculated_at": row.calculated_at.isoformat() if row.calculated_at else None,
            "comment": row.comment}


def _employee_rows(period, organization, query=""):
    if period.status == PayrollPeriod.Status.CLOSED:
        calculations = PayrollCalculation.objects.filter(
            period=period, employee__organization=organization,
            employee__is_owner=False,
        ).select_related("employee").order_by("employee__name", "employee_id")
        if query:
            calculations = calculations.filter(employee__name__icontains=query)
        return [(row.employee, row.salary_amount, row.distributed_costs,
                 row.repairs_count) for row in calculations]
    employees = Employee.objects.filter(organization=organization, is_active=True,
                                        is_owner=False).order_by("name", "pk")
    if query:
        employees = employees.filter(name__icontains=query)
    return [(employee, preview["salary_amount"], preview["distributed_costs"],
             preview["repairs_count"])
            for employee in employees for preview in [payroll_preview(period, employee)]]


def _period_corrections(period, organization):
    rows = IssuedPriceCorrection.objects.filter(order__organization=organization, employee__organization=organization)
    condition = Q(target_period=period)
    if period.status == PayrollPeriod.Status.OPEN:
        condition |= Q(target_period__isnull=True, created_at__date__range=(period.start_date, period.end_date))
    return rows.filter(condition).select_related("order", "employee").order_by("-created_at", "-pk")


@never_cache
@require_GET
def periods(request, slug):
    _access(request)
    status = request.GET.get("status", "all")
    if status not in ("all", PayrollPeriod.Status.OPEN, PayrollPeriod.Status.CLOSED):
        return JsonResponse({"error": "Неизвестный статус периода."}, status=400)
    rows = PayrollPeriod.objects.filter(organization=request.organization).order_by("-start_date", "-pk")
    if status != "all":
        rows = rows.filter(status=status)
    page, error = _page(request, "page", rows)
    if error is not None:
        return error
    items = []
    for period in page.object_list:
        try:
            employee_rows = _employee_rows(period, request.organization)
        except ValidationError:
            return JsonResponse({"error": "Данные периода требуют сверки."}, status=409)
        salary = money(sum((amount for _, amount, _, _ in employee_rows), Decimal("0")))
        paid = SalaryPayment.objects.filter(
            organization=request.organization, employee__organization=request.organization,
            employee__is_owner=False, date__range=(period.start_date, period.end_date),
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        items.append({**_period(period), "employee_count": len(employee_rows),
                      "accrued": str(salary), "paid_in_dates": str(money(paid)),
                      "date_difference": str(money(salary - paid))})
    can_manage = False
    can_pay = False
    try:
        _manage(request)
    except PermissionDenied:
        pass
    else:
        can_pay = True
        can_manage = payroll_creation_available()
    conflicts = open_payroll_period_conflict(request.organization)
    if conflicts:
        can_pay = False
    from finance.models import PayrollCalculation
    confirmed_accrued = PayrollCalculation.objects.filter(
        period__organization=request.organization, period__status=PayrollPeriod.Status.CLOSED,
    ).aggregate(v=Sum("salary_amount"))["v"] or Decimal("0")
    actual_paid = SalaryPayment.objects.filter(organization=request.organization).aggregate(v=Sum("amount"))["v"] or Decimal("0")
    return JsonResponse({"periods": items, "status": status, "pagination": _pagination(page),
                         "can_manage": can_manage, "can_pay": can_pay,
                         "conflicting_open_periods": [{"id": row["id"], "start_date": row["start_date"].isoformat(),
                             "end_date": row["end_date"].isoformat()} for row in conflicts],
                         "confirmed_accrued": str(money(confirmed_accrued)), "actual_paid": str(money(actual_paid)),
                         "can_adjust": request.tenant.member.role == OrganizationMember.Role.OWNER})


@never_cache
@require_GET
def period_detail(request, slug, period_pk):
    _access(request)
    period = PayrollPeriod.objects.filter(pk=period_pk, organization=request.organization).first()
    if period is None:
        raise Http404
    query = request.GET.get("q", "").strip()[:120]
    try:
        all_rows = _employee_rows(period, request.organization)
        rows = [row for row in all_rows if not query or query.casefold() in row[0].name.casefold()]
    except ValidationError:
        return JsonResponse({"error": "Данные периода требуют сверки."}, status=409)
    page, error = _page(request, "page", rows)
    if error is not None:
        return error
    employees = []
    debts = {employee.pk: payroll_debt(request.organization, employee)[2] for employee in
             Employee.objects.filter(organization=request.organization, is_owner=False)}
    summary = {"accrued": str(money(sum((row[1] for row in all_rows), Decimal("0")))),
        "distributed": str(money(sum((row[2] for row in all_rows), Decimal("0")))),
        "debt": str(money(sum((max(value, Decimal("0")) for value in debts.values()), Decimal("0")))),
        "advance": str(money(sum((max(-value, Decimal("0")) for value in debts.values()), Decimal("0")))),
        "paid": str(money(SalaryPayment.objects.filter(organization=request.organization,
            employee_id__in=debts, date__range=(period.start_date, period.end_date)).aggregate(v=Sum("amount"))["v"] or 0)),
        "adjustments": str(money(_period_corrections(period, request.organization).aggregate(v=Sum("salary_delta"))["v"] or 0))}
    history_page, history_error = _page(request, "history_page", SalaryPayment.objects.filter(
        organization=request.organization, employee__organization=request.organization,
        employee__is_owner=False).select_related("employee").order_by("-date", "-pk"), 20)
    if history_error is not None:
        return history_error
    for employee, accrued, distributed, repairs_count in page.object_list:
        current_debt = debts[employee.pk]
        paid = SalaryPayment.objects.filter(
            organization=request.organization, employee=employee,
            date__range=(period.start_date, period.end_date),
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        employees.append({"id": employee.pk, "name": employee.name,
                          "repairs_count": repairs_count, "accrued": str(money(accrued)),
                          "distributed_costs": str(money(distributed)),
                          "paid_in_dates": str(money(paid)), "current_debt": str(current_debt), "settlement": salary_position(current_debt),
                          "next_payment_date": (next_salary_payment_date(employee).isoformat()
                                                if next_salary_payment_date(employee) else None)})
    return JsonResponse({"period": _period(period), "employees": employees, "summary": summary,
                         "payment_history": {"items": [{"id": row.pk, "employee": row.employee.name,
                             "date": row.date.isoformat(), "comment": row.comment, "amount": str(row.amount)}
                             for row in history_page], "pagination": _pagination(history_page)},
                         "corrections": [{"id": row.pk, "employee": row.employee.name,
                             "date": timezone.localdate(row.created_at).isoformat(), "order": row.order.number,
                             "reason": row.reason, "amount": str(row.salary_delta)}
                             for row in _period_corrections(period, request.organization)],
                         "query": query, "pagination": _pagination(page),
                         "payment_note": "Выплаты не закреплены за периодом; показаны по дате. Текущий долг рассчитан по всей истории сотрудника."})


@never_cache
@require_GET
def employee_detail(request, slug, period_pk, employee_pk):
    _access(request)
    period = PayrollPeriod.objects.filter(pk=period_pk, organization=request.organization).first()
    employee = Employee.objects.filter(pk=employee_pk, organization=request.organization,
                                       is_owner=False).first()
    if period is None or employee is None:
        raise Http404
    if period.status == PayrollPeriod.Status.CLOSED:
        calculation = PayrollCalculation.objects.filter(period=period, employee=employee).first()
        if calculation is None:
            raise Http404
        repairs = calculation.repair_snapshots.order_by("repair_date", "pk")
        distributions = [{"name": row.name_snapshot, "amount": str(row.amount),
                          "part_number": row.part_number, "parts_count": row.parts_count}
                         for row in calculation.allocations.order_by("pk")]
        accrued = calculation.salary_amount
        distributed = calculation.distributed_costs
        margin, percent = calculation.repair_margin, calculation.percent
        repair_rows = [{"date": row.repair_date.isoformat(), "description": row.description,
                        "revenue": str(row.revenue), "parts_cost": str(row.parts_cost), "salary_base": str(row.salary_base), "percent": str(row.percent),
                        "salary_amount": str(row.final_salary_amount)} for row in repairs]
    else:
        try:
            preview = payroll_preview(period, employee)
        except ValidationError:
            return JsonResponse({"error": "Данные периода требуют сверки."}, status=409)
        accrued = preview["salary_amount"]
        distributed = preview["distributed_costs"]
        margin, percent = preview["repair_margin"], preview["percent"]
        distributions = [{"name": row["expense"].name, "amount": str(row["amount"]),
                          "part_number": row["part_number"], "parts_count": row["parts_count"]}
                         for row in preview["distributions"]]
        from finance.services import preview_repair_breakdown
        repair_rows = [{"date": row.repair_date.isoformat(),
                        "description": row.description,
                        "revenue": str(row.revenue), "parts_cost": str(row.parts_cost), "salary_base": str(row.salary_base), "percent": str(row.percent),
                        "salary_amount": str(row.final_salary_amount)} for row in preview_repair_breakdown(preview)]
    repair_page, error = _page(request, "repairs_page", repair_rows, 10)
    if error is not None:
        return error
    payments = SalaryPayment.objects.filter(
        organization=request.organization, employee=employee,
        date__range=(period.start_date, period.end_date),
    ).order_by("-date", "-pk")
    payment_page, error = _page(request, "payments_page", payments, 10)
    if error is not None:
        return error
    history_page, error = _page(request, "history_page", SalaryPayment.objects.filter(
        organization=request.organization, employee=employee,
    ).order_by("-date", "-pk"), 10)
    if error is not None:
        return error
    total_accrued, total_paid, current_debt = payroll_debt(request.organization, employee)
    adjustment = money(_period_corrections(period, request.organization).filter(employee=employee).aggregate(v=Sum("salary_delta"))["v"] or 0)
    before_expenses = money(max(margin, Decimal("0")) * percent / Decimal("100"))
    expense_effect = money(before_expenses - (accrued - adjustment))
    paid_in_period = money(payments.aggregate(v=Sum("amount"))["v"] or 0)
    return JsonResponse({"period": _period(period),
                         "employee": {"id": employee.pk, "name": employee.name},
                         "breakdown": {"before_expenses": str(before_expenses), "expense_effect": str(expense_effect),
                             "margin": str(money(margin)), "percent": str(percent), "adjustments": str(adjustment),
                             "paid_in_period": str(paid_in_period), "payable": str(money(max(current_debt, Decimal("0")))),
                             "advance": str(money(max(-current_debt, Decimal("0"))))},
                         "accrued": str(money(accrued)), "distributed_costs": str(money(distributed)),
                         "total_accrued": str(total_accrued), "total_paid": str(total_paid),
                         "current_debt": str(current_debt), "settlement": salary_position(current_debt),
                         "corrections": [{"id": row.pk, "date": timezone.localdate(row.created_at).isoformat(),
                             "order": row.order.number, "reason": row.reason, "amount": str(row.salary_delta)}
                             for row in _period_corrections(period, request.organization).filter(employee=employee)],
                         "distributions": distributions,
                         "repairs": {"items": list(repair_page.object_list),
                                     "pagination": _pagination(repair_page)},
                         "payments": {"items": [{"date": row.date.isoformat(),
                                                  "amount": str(row.amount), "comment": row.comment}
                                                 for row in payment_page.object_list],
                                      "pagination": _pagination(payment_page)},
                         "payment_history": {"items": [{"id": row.pk, "date": row.date.isoformat(),
                            "amount": str(row.amount), "comment": row.comment}
                            for row in history_page.object_list], "pagination": _pagination(history_page)},
                         "payment_note": "Выплаты показаны по дате; текущий долг рассчитан по всей истории сотрудника."})
