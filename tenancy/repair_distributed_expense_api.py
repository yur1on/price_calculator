"""Tenant-scoped distributed expense reads and idempotent creation."""

import hashlib
import json
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, connection, transaction
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from finance.forms import DistributedExpenseForm
from finance.models import DistributedExpense, Employee, Expense, ExpenseCategory
from .finance_services import require_finance, save_distributed_expense
from .models import FinancialPermissionGrant as Grant, Organization, RepairDistributedExpenseCreationOperation


SALT = "repair-react-distributed-expense-v1"


def _read(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    try:
        require_finance(request.organization, request.user, request.tenant.member, Grant.Code.VIEW_FINANCE)
    except PermissionDenied:
        require_finance(request.organization, request.user, request.tenant.member, Grant.Code.MANAGE_INCOME_EXPENSE)


def _manage(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_finance(request.organization, request.user, request.tenant.member, Grant.Code.MANAGE_INCOME_EXPENSE)


def _can_see_payroll(request):
    try:
        require_finance(request.organization, request.user, request.tenant.member, Grant.Code.VIEW_ALL_PAYROLL)
    except PermissionDenied:
        try:
            require_finance(request.organization, request.user, request.tenant.member, Grant.Code.MANAGE_PAYROLL)
        except PermissionDenied:
            return False
    return True


def _schema_ready():
    with connection.cursor() as cursor:
        return RepairDistributedExpenseCreationOperation._meta.db_table in connection.introspection.table_names(cursor)


def _token_key(request):
    try:
        payload = signing.loads(request.POST.get("token", ""), salt=SALT)
        if not isinstance(payload, dict) or payload.get("organization") != request.organization.pk or payload.get("user") != request.user.pk:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
        raise ValidationError("Ключ формы недействителен. Откройте форму снова.")


def _form(organization, data=None, instance=None):
    form = DistributedExpenseForm(data, instance=instance or DistributedExpense(organization=organization))
    form.fields["category"].queryset = ExpenseCategory.objects.filter(organization=organization)
    form.fields["source_expense"].queryset = Expense.objects.filter(organization=organization)
    form.fields["employees"].queryset = Employee.objects.filter(
        organization=organization, is_active=True, is_owner=False)
    return form


def _row(item, *, payroll_visible=False):
    data = {"id": item.pk, "name": item.name, "category": item.category.name,
            "source_expense": ({"id": item.source_expense_id, "description": item.source_expense.description}
                               if item.source_expense_id else None),
            "start_date": item.start_date.isoformat(), "total_cost": str(item.total_cost),
            "periods_count": item.periods_count, "per_period_amount": str(item.per_period_amount),
            "used_periods": item.used_periods, "distributed_amount": str(item.distributed_amount),
            "remaining_amount": str(item.remaining_amount), "is_active": item.is_active,
            "finished_at": item.finished_at.isoformat() if item.finished_at else None,
            "comment": item.comment}
    if payroll_visible:
        data["employees"] = [{"id": person.pk, "name": person.name} for person in item.employees.all()]
    return data


@never_cache
@require_GET
def listing(request, slug):
    _read(request)
    status = request.GET.get("status", "all")
    if status not in ("all", "active", "finished"):
        return JsonResponse({"error": "Неизвестный статус."}, status=400)
    query = request.GET.get("q", "").strip()[:120]
    raw_page = request.GET.get("page", "1")
    if not raw_page.isascii() or not raw_page.isdecimal() or len(raw_page) > 9 or int(raw_page) < 1:
        return JsonResponse({"error": "Некорректный номер страницы."}, status=400)
    rows = DistributedExpense.objects.filter(organization=request.organization).select_related(
        "category", "source_expense").prefetch_related("employees").order_by("-start_date", "-pk")
    if status != "all":
        rows = rows.filter(is_active=(status == "active"))
    if query:
        rows = rows.filter(name__icontains=query)
    page = Paginator(rows, 12).get_page(int(raw_page))
    try:
        _manage(request)
    except PermissionDenied:
        can_create = False
    else:
        can_create = _schema_ready()
    payroll_visible = _can_see_payroll(request)
    return JsonResponse({"items": [_row(item, payroll_visible=payroll_visible) for item in page.object_list],
        "query": query, "status": status, "can_create": can_create,
        "pagination": {"page": page.number, "total": page.paginator.count,
            "total_pages": page.paginator.num_pages, "has_next": page.has_next(),
            "has_previous": page.has_previous()}})


@never_cache
@require_GET
def detail(request, slug, pk):
    _read(request)
    item = DistributedExpense.objects.filter(pk=pk, organization=request.organization).select_related(
        "category", "source_expense").prefetch_related("employees").first()
    if item is None:
        raise Http404
    payroll_visible = _can_see_payroll(request)
    result = {"expense": _row(item, payroll_visible=payroll_visible)}
    if payroll_visible:
        rows = item.allocations.filter(calculation__period__organization=request.organization).select_related(
            "calculation__period", "calculation__employee").order_by("calculation__period__start_date", "pk")
        result["allocations"] = [{"period": f"{row.calculation.period.start_date.isoformat()} — {row.calculation.period.end_date.isoformat()}",
            "employee": row.calculation.employee.name, "amount": str(row.amount),
            "name_snapshot": row.name_snapshot, "part_number": row.part_number,
            "parts_count": row.parts_count, "accounted_after": str(row.accounted_after),
            "remaining_after": str(row.remaining_after)} for row in rows]
    return JsonResponse(result)


@never_cache
@require_GET
def options(request, slug):
    _manage(request)
    if not _schema_ready():
        return JsonResponse({"error": "Создание распределяемых расходов станет доступно после обновления схемы."}, status=503)
    token = signing.dumps({"organization": request.organization.pk, "user": request.user.pk,
                           "key": str(uuid4())}, salt=SALT)
    try:
        zone = ZoneInfo(request.organization.time_zone)
    except ZoneInfoNotFoundError:
        zone = timezone.get_default_timezone()
    return JsonResponse({"token": token, "today": timezone.now().astimezone(zone).date().isoformat(),
        "categories": [{"id": row.pk, "name": row.name} for row in ExpenseCategory.objects.filter(
            organization=request.organization).order_by("sort_order", "name")],
        "sources": [{"id": row.pk, "description": row.description, "amount": str(row.amount)}
                    for row in Expense.objects.filter(organization=request.organization).order_by("-date", "-pk")],
        "employees": [{"id": row.pk, "name": row.name} for row in Employee.objects.filter(
            organization=request.organization, is_active=True, is_owner=False).order_by("name", "pk")]})


@never_cache
@require_POST
def create(request, slug):
    _manage(request)
    if not _schema_ready():
        return JsonResponse({"error": "Создание распределяемых расходов станет доступно после обновления схемы."}, status=503)
    allowed = {"name", "category", "source_expense", "employees", "start_date", "total_cost",
               "periods_count", "comment", "is_active", "token"}
    if set(request.POST) - allowed or any(len(request.POST.getlist(name)) != 1 for name in set(request.POST) - {"employees"}):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _token_key(request)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    try:
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=request.organization.pk)
            previous = RepairDistributedExpenseCreationOperation.objects.filter(
                organization=request.organization, operation_key=key).select_related("distributed_expense").first()
            if previous and previous.author_id != request.user.pk:
                return JsonResponse({"error": "Ключ операции уже использован другим пользователем."}, status=409)
            if previous and previous.distributed_expense.organization_id != request.organization.pk:
                raise Http404
            form = _form(request.organization, request.POST,
                         instance=previous.distributed_expense if previous else None)
            if not form.is_valid():
                return JsonResponse({"errors": {name: [str(value) for value in values]
                    for name, values in form.errors.items()}}, status=400)
            cleaned = form.cleaned_data
            canonical = {"name": cleaned["name"], "category": cleaned["category"].pk,
                "source_expense": cleaned["source_expense"].pk if cleaned["source_expense"] else None,
                "employees": sorted(row.pk for row in cleaned["employees"]),
                "start_date": cleaned["start_date"].isoformat(), "total_cost": str(cleaned["total_cost"]),
                "periods_count": cleaned["periods_count"], "comment": cleaned["comment"],
                "is_active": cleaned["is_active"]}
            digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False,
                                               separators=(",", ":")).encode()).hexdigest()
            if previous:
                if previous.request_digest != digest:
                    return JsonResponse({"error": "Ключ операции уже использован для других данных."}, status=409)
                return JsonResponse({"expense": _row(previous.distributed_expense,
                    payroll_visible=_can_see_payroll(request)), "created": False})
            values = {"name": cleaned["name"], "category_id": cleaned["category"].pk,
                "source_expense_id": canonical["source_expense"], "start_date": cleaned["start_date"],
                "total_cost": cleaned["total_cost"], "periods_count": cleaned["periods_count"],
                "comment": cleaned["comment"], "is_active": cleaned["is_active"]}
            item = save_distributed_expense(organization=request.organization, user=request.user,
                member=request.tenant.member, values=values, employee_ids=canonical["employees"])
            RepairDistributedExpenseCreationOperation.objects.create(
                organization=request.organization, operation_key=key, author=request.user,
                request_digest=digest, distributed_expense=item)
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Расход уже создан или связан с другой операцией. Обновите список."}, status=409)
    return JsonResponse({"expense": _row(item, payroll_visible=_can_see_payroll(request)),
                         "created": True}, status=201)
