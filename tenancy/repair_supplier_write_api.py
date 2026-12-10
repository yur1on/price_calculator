"""Tenant-scoped React supplier writes through the existing form and service."""

import hashlib
import json
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from finance.models import Supplier

from .models import Organization, RepairSupplierCreationOperation
from .stock_forms import TenantSupplierForm
from .stock_services import require_purchasing, save_supplier


TOKEN_SALT = "repair-react-supplier-create-v1"


def supplier_creation_available():
    """Keep the dev CRM usable until migration 0023 is authorized there."""
    with connection.cursor() as cursor:
        return RepairSupplierCreationOperation._meta.db_table in connection.introspection.table_names(cursor)


def _access(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_purchasing(request)


def _errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _validation_errors(exc):
    if hasattr(exc, "message_dict"):
        return {name: [str(message) for message in messages] for name, messages in exc.message_dict.items()}
    return {"__all__": [str(message) for message in exc.messages]}


def _supplier_json(supplier, slug):
    return {
        "id": supplier.pk, "name": supplier.name,
        "contact_person": supplier.contact_person, "phone": supplier.phone,
        "messenger": supplier.messenger, "comment": supplier.comment,
        "is_active": supplier.is_active,
        "react_url": reverse("tenant_crm:repair_react_supplier_detail", kwargs={
            "slug": slug, "supplier_pk": supplier.pk,
        }),
    }


def _valid_fields(data, *, create):
    allowed = set(TenantSupplierForm.base_fields)
    if create:
        allowed.add("token")
    return set(data).issubset(allowed) and all(len(data.getlist(name)) == 1 for name in data)


def _digest(data):
    """Normalize each Django form field before checking an existing key.

    A full ModelForm uniqueness check cannot run on replay: the original
    supplier now owns that name, and may have been edited since creation.
    """
    form = TenantSupplierForm()
    cleaned = {}
    errors = {}
    for name, field in form.fields.items():
        try:
            cleaned[name] = field.clean(data.get(name))
        except ValidationError as exc:
            errors[name] = exc.messages
    if errors:
        raise ValidationError(errors)
    canonical = json.dumps(cleaned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _key(raw, request):
    try:
        payload = signing.loads(raw, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or any((
            payload.get("organization") != request.organization.pk,
            payload.get("user") != request.user.pk,
            payload.get("action") != "supplier_create",
        )):
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма поставщика устарела или относится к другой мастерской. Откройте её снова.")


@never_cache
@require_GET
def creation_token(request, slug):
    _access(request)
    if not supplier_creation_available():
        return JsonResponse({"error": "Создание поставщиков станет доступно после обновления схемы мастерской."}, status=503)
    return JsonResponse({"token": signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "action": "supplier_create", "key": str(uuid4()),
    }, salt=TOKEN_SALT)})


@never_cache
@require_POST
def create(request, slug):
    _access(request)
    if not supplier_creation_available():
        return JsonResponse({"error": "Создание поставщиков станет доступно после обновления схемы мастерской."}, status=503)
    if not _valid_fields(request.POST, create=True):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _key(request.POST.get("token", ""), request)
        digest = _digest(request.POST)
    except ValidationError as exc:
        return JsonResponse({"errors": _validation_errors(exc)}, status=400)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().filter(
            pk=request.organization.pk, is_active=True,
            business_type=Organization.BusinessType.DEVICE_REPAIR,
        ).first()
        if organization is None:
            raise Http404
        previous = RepairSupplierCreationOperation.objects.select_related("supplier").filter(
            organization=organization, operation_key=key,
        ).first()
        if previous:
            if previous.request_digest != digest:
                return JsonResponse({"error": "Этот ключ уже использован для других данных. Откройте новую форму."}, status=409)
            if previous.supplier.organization_id != organization.pk:
                raise Http404
            return JsonResponse({"supplier": _supplier_json(previous.supplier, slug), "created": False})
        form = TenantSupplierForm(request.POST)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        try:
            supplier = save_supplier(request, form.cleaned_data)
        except ValidationError as exc:
            return JsonResponse({"errors": _validation_errors(exc)}, status=400)
        except IntegrityError:
            return JsonResponse({"errors": {"name": ["Поставщик с таким названием уже существует."]}}, status=400)
        RepairSupplierCreationOperation.objects.create(
            organization=organization, operation_key=key, supplier=supplier,
            request_digest=digest,
        )
    return JsonResponse({"supplier": _supplier_json(supplier, slug), "created": True}, status=201)


@never_cache
@require_POST
def update(request, slug, supplier_pk):
    _access(request)
    if not _valid_fields(request.POST, create=False):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    current = Supplier.objects.filter(pk=supplier_pk, organization=request.organization).first()
    if current is None:
        raise Http404
    form = TenantSupplierForm(request.POST, instance=current)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    try:
        supplier = save_supplier(request, form.cleaned_data, pk=supplier_pk)
    except ValidationError as exc:
        return JsonResponse({"errors": _validation_errors(exc)}, status=400)
    except IntegrityError:
        return JsonResponse({"errors": {"name": ["Поставщик с таким названием уже существует."]}}, status=400)
    return JsonResponse({"supplier": _supplier_json(supplier, slug)})
