"""Tenant-scoped React expense and other-income writes through Django finance forms."""

import hashlib
import json
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.core.paginator import EmptyPage, Paginator
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from finance.forms import ExpenseForm, OtherIncomeForm
from finance.models import Expense, ExpenseCategory, OtherIncome

from .finance_services import require_finance, save_record
from .models import FinancialPermissionGrant, Organization, RepairFinanceEntryOperation


SALT = "repair-react-finance-entry-v1"
KINDS = {"expense": (Expense, ExpenseForm), "income": (OtherIncome, OtherIncomeForm)}
FIELDS = {"expense": frozenset({"date", "category", "description", "amount", "comment", "token"}),
          "income": frozenset({"date", "description", "amount", "comment", "token"})}


def _access(request, kind):
    if kind not in KINDS:
        raise Http404
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)


def finance_entry_operation_available():
    with connection.cursor() as cursor:
        return RepairFinanceEntryOperation._meta.db_table in connection.introspection.table_names(cursor)


def _token(request, kind):
    return signing.dumps({"organization": request.organization.pk, "user": request.user.pk,
                          "kind": kind, "key": str(uuid4())}, salt=SALT)


def _key(request, kind):
    try:
        payload = signing.loads(request.POST.get("token", ""), salt=SALT)
        if not isinstance(payload, dict) or (payload.get("organization") != request.organization.pk
            or payload.get("user") != request.user.pk or payload.get("kind") != kind):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
        raise ValidationError("Ключ формы недействителен. Откройте форму снова.")


def _form(request, kind, instance=None, previous=None):
    model, form_type = KINDS[kind]
    form = form_type(request.POST or None, instance=instance or model(organization=request.organization))
    if kind == "expense":
        current_category = instance.category_id if instance and instance.pk else None
        previous_category = previous.expense.category_id if previous and previous.expense_id else None
        form.fields["category"].queryset = ExpenseCategory.objects.filter(
            organization=request.organization,
        ).filter(Q(is_active=True) | Q(pk=current_category) | Q(pk=previous_category))
    return form


def _errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _digest(kind, values):
    canonical = {"kind": kind, "date": values["date"].isoformat(),
                 "amount": str(values["amount"].quantize(Decimal("0.01"))),
                 "description": values["description"], "comment": values["comment"]}
    if kind == "expense":
        canonical["category_id"] = values["category"].pk
    return hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _result(kind, row):
    values = {"id": row.pk, "kind": kind, "date": row.date.isoformat(),
              "description": row.description, "amount": str(row.amount), "comment": row.comment}
    if kind == "expense":
        values["category"] = row.category_id
    return values


def _save_values(kind, form):
    values = dict(form.cleaned_data)
    if kind == "expense":
        values["category_id"] = values.pop("category").pk
    return values


@never_cache
@require_GET
def options(request, slug, kind):
    _access(request, kind)
    if not finance_entry_operation_available():
        return JsonResponse({"error": "Создание станет доступно после обновления схемы мастерской."}, status=503)
    today = timezone.now().astimezone(ZoneInfo(request.organization.time_zone)).date()
    categories = list(ExpenseCategory.objects.filter(organization=request.organization,
        is_active=True).order_by("sort_order", "name").values("id", "name")) if kind == "expense" else []
    return JsonResponse({"token": _token(request, kind), "today": today.isoformat(),
                         "categories": categories})


@never_cache
@require_POST
def create(request, slug, kind):
    _access(request, kind)
    if not finance_entry_operation_available():
        return JsonResponse({"error": "Создание станет доступно после обновления схемы мастерской."}, status=503)
    if set(request.POST) - FIELDS[kind] or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _key(request, kind)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    previous = RepairFinanceEntryOperation.objects.filter(
        organization=request.organization, kind=kind, operation_key=key).select_related("expense", "income").first()
    form = _form(request, kind, previous=previous)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    digest = _digest(kind, form.cleaned_data)
    model = KINDS[kind][0]
    try:
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=request.organization.pk)
            previous = RepairFinanceEntryOperation.objects.filter(
                organization=request.organization, kind=kind, operation_key=key,
            ).select_related("expense", "income").first()
            if previous:
                if previous.author_id != request.user.pk or previous.request_digest != digest:
                    return JsonResponse({"error": "Ключ операции уже использован для других данных."}, status=409)
                row = previous.expense if kind == "expense" else previous.income
                if row is None or row.organization_id != request.organization.pk:
                    raise Http404
                return JsonResponse({"entry": _result(kind, row), "created": False})
            row = save_record(organization=request.organization, user=request.user,
                              member=request.tenant.member, model=model, values=_save_values(kind, form))
            RepairFinanceEntryOperation.objects.create(
                organization=request.organization, kind=kind, operation_key=key,
                author=request.user, request_digest=digest,
                expense=row if kind == "expense" else None,
                income=row if kind == "income" else None,
            )
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Операция уже обрабатывается. Повторите с тем же ключом."}, status=409)
    return JsonResponse({"entry": _result(kind, row), "created": True}, status=201)


@never_cache
@require_http_methods(["GET", "POST"])
def detail(request, slug, kind, pk):
    _access(request, kind)
    model = KINDS[kind][0]
    row = model.objects.filter(pk=pk, organization=request.organization).first()
    if row is None:
        raise Http404
    if request.method == "GET":
        categories = list(ExpenseCategory.objects.filter(organization=request.organization)
            .filter(Q(is_active=True) | Q(pk=row.category_id)).order_by("sort_order", "name")
            .values("id", "name")) if kind == "expense" else []
        return JsonResponse({"entry": _result(kind, row), "categories": categories})
    allowed = FIELDS[kind] - {"token"}
    if set(request.POST) - allowed or any(len(request.POST.getlist(name)) != 1 for name in request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = _form(request, kind, instance=row)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    try:
        updated = save_record(organization=request.organization, user=request.user,
            member=request.tenant.member, model=model, values=_save_values(kind, form), pk=pk)
    except ValidationError as exc:
        return JsonResponse({"errors": {"__all__": exc.messages}}, status=400)
    return JsonResponse({"entry": _result(kind, updated)})

@never_cache
@require_GET
def entries(request, slug):
    """Expense/income list for finance managers without overview permission."""
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_finance(request.organization, request.user, request.tenant.member,
                    FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
    kind = request.GET.get("kind", "expense")
    query = request.GET.get("q", "").strip()
    from_raw, to_raw = request.GET.get("from", ""), request.GET.get("to", "")
    page_raw = request.GET.get("page", "1")
    if (kind not in KINDS or len(query) > 120 or len(from_raw) > 10 or len(to_raw) > 10
            or not page_raw.isascii() or not page_raw.isdecimal()
            or len(page_raw) > 8 or int(page_raw) < 1):
        return JsonResponse({"error": "Неверные параметры списка."}, status=400)
    try:
        from_date = date.fromisoformat(from_raw) if from_raw else None
        to_date = date.fromisoformat(to_raw) if to_raw else None
    except ValueError:
        return JsonResponse({"error": "Неверные даты списка."}, status=400)
    if from_date and to_date and from_date > to_date:
        return JsonResponse({"error": "Начало периода позже конца."}, status=400)
    model = KINDS[kind][0]
    rows = model.objects.filter(organization=request.organization)
    if kind == "expense":
        rows = rows.filter(category__organization=request.organization).select_related("category")
    if query:
        rows = rows.filter(Q(description__icontains=query) | Q(comment__icontains=query))
    if from_date:
        rows = rows.filter(date__gte=from_date)
    if to_date:
        rows = rows.filter(date__lte=to_date)
    paginator = Paginator(rows.order_by("-date", "-pk"), 20)
    try:
        page = paginator.page(int(page_raw))
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    items = [{**_result(kind, row),
              "category_name": row.category.name if kind == "expense" else "Дополнительные доходы"}
             for row in page.object_list]
    return JsonResponse({"kind": kind, "query": query, "from": from_raw, "to": to_raw,
                         "entries": items, "can_create": finance_entry_operation_available(),
                         "pagination": {"page": page.number, "total": paginator.count,
                                        "total_pages": paginator.num_pages,
                                        "has_next": page.has_next(), "has_previous": page.has_previous()}})
