"""Physical supplier return adapter; no settlement or financial fields."""

from uuid import UUID, uuid4

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError
from django.db.models import Exists, OuterRef, Q
from django.http import Http404, JsonResponse
from django.core.paginator import EmptyPage, Paginator
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from crm.models import CRMOrderPartUsage
from finance.models import PartItem, RepairPart, SupplierReturn, WarrantyClaim

from .stock_services import require_stock_receipt
from .supplier_return_services import create_physical_supplier_return, supplier_return_schema_ready


TOKEN_SALT = "repair-physical-supplier-return-v1"


class PhysicalReturnForm(forms.Form):
    token = forms.CharField()
    supplier_id = forms.IntegerField(min_value=1)
    date = forms.DateField()
    reason = forms.CharField(max_length=200, strip=True)


def _item(request, item_pk):
    item = PartItem.objects.select_related("receipt__part", "receipt__supplier").filter(
        pk=item_pk, receipt__organization=request.organization,
        receipt__part__organization=request.organization,
        receipt__supplier__organization=request.organization,
    ).first()
    if item is None:
        raise Http404
    return item


def _available_items(request):
    return PartItem.objects.filter(
        receipt__organization=request.organization,
        receipt__part__organization=request.organization,
        receipt__supplier__organization=request.organization,
        status=PartItem.Status.IN_STOCK, warehouse_issue__isnull=True,
    ).annotate(
        has_return=Exists(SupplierReturn.objects.filter(part_item_id=OuterRef("pk"))),
        has_usage=Exists(CRMOrderPartUsage.objects.filter(
            part_item_id=OuterRef("pk"), status=CRMOrderPartUsage.Status.INSTALLED,
        )),
        has_repair_part=Exists(RepairPart.objects.filter(part_item_id=OuterRef("pk"))),
        has_warranty=Exists(WarrantyClaim.objects.filter(
            Q(part_item_id=OuterRef("pk")) | Q(replacement_part_item_id=OuterRef("pk")),
        )),
    ).filter(has_return=False, has_usage=False, has_repair_part=False, has_warranty=False)


def _unavailable():
    return JsonResponse({"error": "Возврат поставщику пока недоступен: схема базы не подготовлена."}, status=503)


@never_cache
@require_http_methods(["GET"])
def available_items(request, slug):
    require_stock_receipt(request)
    if not supplier_return_schema_ready():
        return _unavailable()
    query = request.GET.get("q", "").strip()
    page_raw = request.GET.get("page", "1")
    if (len(query) > 120 or len(page_raw) > 8 or not page_raw.isascii()
            or not page_raw.isdecimal() or int(page_raw) < 1):
        return JsonResponse({"error": "Неверные параметры поиска."}, status=400)
    items = _available_items(request)
    if query:
        search = Q(receipt__part__name__icontains=query) | Q(receipt__supplier__name__icontains=query)
        if query.startswith("P") and query[1:].isdigit() and len(query[1:]) <= 12:
            search |= Q(pk=int(query[1:]))
        items = items.filter(search)
    pager = Paginator(items.select_related("receipt__part", "receipt__supplier").order_by("-pk"), 20)
    try:
        page = pager.page(int(page_raw))
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    return JsonResponse({
        "items": [{"id": item.pk, "code": item.inventory_code,
                   "part": item.receipt.part.name, "supplier": item.receipt.supplier.name,
                   "supplier_id": item.receipt.supplier_id,
                   "api_url": reverse("tenant_crm:repair_supplier_physical_return", kwargs={
                       "slug": request.organization.slug, "item_pk": item.pk,
                   })} for item in page.object_list],
        "pagination": {"page": page.number, "total_pages": pager.num_pages,
                       "total": pager.count, "has_next": page.has_next()},
    })


def _key(raw, request, item_pk):
    try:
        payload = signing.loads(raw, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or (
            payload.get("organization") != request.organization.pk
            or payload.get("user") != request.user.pk
            or payload.get("item") != item_pk
            or payload.get("action") != "physical_supplier_return"
        ):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValidationError("Форма возврата устарела или относится к другому пользователю.") from exc


@never_cache
@require_http_methods(["GET", "POST"])
def physical_return(request, slug, item_pk):
    require_stock_receipt(request)
    if not supplier_return_schema_ready():
        return _unavailable()
    item = _item(request, item_pk)
    if request.method == "GET":
        if not _available_items(request).filter(pk=item.pk).exists():
            return JsonResponse({"error": "Деталь недоступна для возврата."}, status=409)
        token = signing.dumps({
            "organization": request.organization.pk, "user": request.user.pk,
            "item": item.pk, "action": "physical_supplier_return", "key": str(uuid4()),
        }, salt=TOKEN_SALT)
        return JsonResponse({"token": token, "item": {"id": item.pk,
            "code": item.inventory_code, "part": item.receipt.part.name,
            "supplier_id": item.receipt.supplier_id, "supplier": item.receipt.supplier.name},
            "date": timezone.localdate().isoformat()})

    if not set(request.POST).issubset(PhysicalReturnForm.base_fields) or any(
        len(request.POST.getlist(name)) != 1 for name in request.POST
    ):
        return JsonResponse({"error": "Недопустимые поля возврата."}, status=400)
    form = PhysicalReturnForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": {key: list(value) for key, value in form.errors.items()}}, status=400)
    try:
        key = _key(form.cleaned_data["token"], request, item_pk)
        row, created = create_physical_supplier_return(
            request, item_id=item_pk, supplier_id=form.cleaned_data["supplier_id"],
            returned_on=form.cleaned_data["date"], reason=form.cleaned_data["reason"],
            operation_key=key,
        )
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=409)
    except IntegrityError:
        return JsonResponse({"error": "Эта деталь уже возвращена поставщику."}, status=409)
    except DatabaseError:
        return JsonResponse({"error": "Не удалось сохранить возврат. Повторите попытку."}, status=500)
    return JsonResponse({"created": created, "return": {
        "id": row.pk, "item_id": row.part_item_id, "status": row.status,
        "date": row.date.isoformat(), "reason": row.reason,
    }}, status=201 if created else 200)
