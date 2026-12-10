"""Tenant-scoped React catalog API; Django form and service own validation and writes."""

import hashlib
import json
from decimal import Decimal
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import EmptyPage, Paginator
from django.db import transaction
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import Organization, RepairServiceCreationOperation
from .work_forms import TenantCatalogForm
from .work_services import catalog_for_organization, require_catalog_manager, save_catalog_service


TOKEN_SALT = "repair-react-service-create-v1"
SORTS = {
    "default": ("sort_order", "name", "pk"),
    "name": ("name", "pk"),
    "price_asc": ("default_price", "name", "pk"),
    "price_desc": ("-default_price", "name", "pk"),
    "newest": ("-pk",),
}


def _access(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_catalog_manager(
        organization=request.organization, user=request.user, member=request.tenant.member,
    )


def _service_json(service):
    return {
        "id": service.pk, "name": service.name,
        "default_price": str(service.default_price), "description": service.description,
        "is_active": service.is_active, "sort_order": service.sort_order,
    }


def _form_errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _validation_errors(exc):
    if hasattr(exc, "message_dict"):
        return {name: [str(message) for message in messages] for name, messages in exc.message_dict.items()}
    return {"__all__": exc.messages}


def _valid_fields(data, *, create):
    allowed = set(TenantCatalogForm.base_fields)
    if create:
        allowed.add("token")
    return set(data).issubset(allowed) and all(len(data.getlist(name)) == 1 for name in data)


def _digest(cleaned):
    normalized = {
        "name": cleaned["name"].strip(),
        "default_price": format(Decimal(cleaned["default_price"]), ".2f"),
        "description": cleaned["description"],
        "is_active": bool(cleaned["is_active"]),
        "sort_order": int(cleaned["sort_order"]),
    }
    canonical = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _verified_key(raw, request):
    try:
        payload = signing.loads(raw, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or any((
            payload.get("organization") != request.organization.pk,
            payload.get("user") != request.user.pk,
            payload.get("action") != "service_create",
        )):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма услуги устарела или относится к другой мастерской. Откройте её снова.")


@never_cache
@require_GET
def creation_token(request, slug):
    _access(request)
    return JsonResponse({"token": signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "action": "service_create", "key": str(uuid4()),
    }, salt=TOKEN_SALT)})


@never_cache
@require_http_methods(["GET", "POST"])
def services(request, slug):
    _access(request)
    if request.method == "POST":
        return _create(request)
    query = request.GET.get("q", "").strip()
    sort = request.GET.get("sort", "default")
    page_raw = request.GET.get("page", "1")
    if (len(query) > 160 or sort not in SORTS or len(page_raw) > 8
            or not page_raw.isascii() or not page_raw.isdecimal() or int(page_raw) < 1):
        return JsonResponse({"error": "Неверные параметры каталога."}, status=400)
    rows = catalog_for_organization(
        organization=request.organization, user=request.user, member=request.tenant.member,
    )
    if query:
        rows = rows.filter(name__icontains=query)
    paginator = Paginator(rows.order_by(*SORTS[sort]), 20)
    try:
        page = paginator.page(int(page_raw))
    except EmptyPage:
        return JsonResponse({"error": "Страница не найдена."}, status=400)
    return JsonResponse({
        "query": query, "sort": sort,
        "pagination": {"page": page.number, "page_size": 20, "total": paginator.count,
                       "total_pages": paginator.num_pages, "has_next": page.has_next(),
                       "has_previous": page.has_previous()},
        "services": [_service_json(service) for service in page.object_list],
    })


def _create(request):
    if not _valid_fields(request.POST, create=True):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _verified_key(request.POST.get("token", ""), request)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    form = TenantCatalogForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": _form_errors(form)}, status=400)
    digest = _digest(form.cleaned_data)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().filter(
            pk=request.organization.pk, is_active=True,
            business_type=Organization.BusinessType.DEVICE_REPAIR,
        ).first()
        if organization is None:
            raise Http404
        previous = RepairServiceCreationOperation.objects.select_related("service").filter(
            organization=organization, operation_key=key,
        ).first()
        if previous:
            if previous.request_digest != digest:
                return JsonResponse({"error": "Этот ключ уже использован для других данных. Откройте новую форму."}, status=409)
            if previous.service.organization_id != organization.pk:
                raise Http404
            return JsonResponse({"service": _service_json(previous.service), "created": False})
        try:
            service = save_catalog_service(
                organization=organization, user=request.user, member=request.tenant.member,
                **form.cleaned_data,
            )
        except ValidationError as exc:
            return JsonResponse({"errors": _validation_errors(exc)}, status=400)
        RepairServiceCreationOperation.objects.create(
            organization=organization, operation_key=key, service=service, request_digest=digest,
        )
    return JsonResponse({"service": _service_json(service), "created": True}, status=201)


@never_cache
@require_POST
def update_service(request, slug, service_pk):
    _access(request)
    if not _valid_fields(request.POST, create=False):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    form = TenantCatalogForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": _form_errors(form)}, status=400)
    try:
        service = save_catalog_service(
            organization=request.organization, user=request.user, member=request.tenant.member,
            pk=service_pk, **form.cleaned_data,
        )
    except ValidationError as exc:
        return JsonResponse({"errors": _validation_errors(exc)}, status=400)
    return JsonResponse({"service": _service_json(service)})
