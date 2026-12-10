"""React management of the existing tenant device catalog."""

import hashlib
import json
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from crm.models import CRMBrand, CRMDeviceModel, CRMDeviceType, CRMIssueTemplate

from .models import Organization, RepairDeviceCatalogCreationOperation
from .repair_settings_api import _access, _errors
from .settings_forms import CATALOG_SETTINGS
from .settings_services import save_catalog_setting, toggle_catalog_setting


TOKEN_SALT = "repair-device-catalog-create-v1"
KINDS = {"device-types": ("device_type", CRMDeviceType),
         "brands": ("brand", CRMBrand), "models": ("model", CRMDeviceModel)}


def _kind(kind):
    if kind not in KINDS:
        raise Http404
    return KINDS[kind][0]


def _scope(organization, kind):
    model = KINDS[kind][1]
    return model.objects.filter(brand__organization=organization) if kind == "models" else model.objects.filter(organization=organization)


def _row(item, kind):
    value = {"id": item.pk, "name": item.name, "is_active": item.is_active, "sort_order": item.sort_order}
    if kind == "models":
        value.update(brand_id=item.brand_id, brand_name=item.brand.name)
    return value


def _digest(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validated_values(cleaned, kind):
    value = {"name": cleaned["name"].strip(), "is_active": bool(cleaned["is_active"]),
             "sort_order": int(cleaned["sort_order"])}
    if kind == "models":
        value["brand"] = cleaned["brand"].pk
    return value


def _replay_values(data, kind):
    if data.get("is_active", "") not in ("", "on", "1", "true", "false", "0"):
        raise ValueError
    value = {"name": data["name"].strip(),
             "is_active": data.get("is_active", "") in ("on", "1", "true"),
             "sort_order": int(data.get("sort_order", "0"))}
    if kind == "models":
        value["brand"] = int(data["brand"])
    return value


def _form(request, kind, instance=None):
    form_class = CATALOG_SETTINGS[kind][1]
    kwargs = {"organization": request.organization} if kind == "models" else {}
    return form_class(request.POST, instance=instance, **kwargs)


def _errors_from_exception(exc):
    return exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}


def _strict(request, allowed):
    return (set(request.POST) <= allowed and all(len(request.POST.getlist(name)) == 1 for name in request.POST)
            and not request.FILES)


@never_cache
@require_GET
def list_catalog(request, slug):
    _access(request)
    return JsonResponse({
        "issues": [{**_row(item, "issues"), "text": item.text} for item in CRMIssueTemplate.objects.filter(organization=request.organization).order_by("sort_order", "name", "pk")],
        "device_types": [_row(item, "device-types") for item in _scope(request.organization, "device-types").order_by("sort_order", "name", "pk")],
        "brands": [_row(item, "brands") for item in _scope(request.organization, "brands").order_by("sort_order", "name", "pk")],
        "models": [_row(item, "models") for item in _scope(request.organization, "models").select_related("brand").order_by("brand__name", "sort_order", "name", "pk")],
    })


@never_cache
@require_GET
def creation_token(request, slug, kind):
    _access(request)
    operation_kind = _kind(kind)
    return JsonResponse({"token": signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "kind": operation_kind, "key": str(uuid4()),
    }, salt=TOKEN_SALT)})


def _verified_key(raw, request, operation_kind):
    try:
        value = signing.loads(raw, salt=TOKEN_SALT, max_age=7200)
        if (value["organization"] != request.organization.pk or value["user"] != request.user.pk
                or value["kind"] != operation_kind):
            raise ValueError
        return UUID(value["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Ключ операции недействителен. Откройте новую форму.")


@never_cache
@require_POST
def create(request, slug, kind):
    _access(request)
    operation_kind = _kind(kind)
    fields = set(CATALOG_SETTINGS[kind][1].Meta.fields)
    if not _strict(request, fields | {"token"}) or not {"name", "token"} <= set(request.POST):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _verified_key(request.POST.get("token", ""), request, operation_kind)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(pk=request.organization.pk)
        previous = RepairDeviceCatalogCreationOperation.objects.filter(
            organization=organization, kind=operation_kind, operation_key=key,
        ).first()
        if previous is not None:
            try:
                digest = _digest(_replay_values(request.POST, kind))
            except (ValueError, KeyError):
                digest = None
            if digest != previous.request_digest:
                return JsonResponse({"error": "Этот ключ уже использован для других данных."}, status=409)
            item = getattr(previous, operation_kind if operation_kind != "model" else "device_model")
            if not _scope(organization, kind).filter(pk=item.pk).exists():
                raise Http404
            return JsonResponse({"item": _row(item, kind), "created": False})
        form = _form(request, kind)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        digest = _digest(_validated_values(form.cleaned_data, kind))
        try:
            item = save_catalog_setting(
                organization=organization, user=request.user, member=request.tenant.member,
                kind=kind, form=form,
            )
        except ValidationError as exc:
            return JsonResponse({"errors": _errors_from_exception(exc)}, status=400)
        result_field = operation_kind if operation_kind != "model" else "device_model"
        RepairDeviceCatalogCreationOperation.objects.create(
            organization=organization, kind=operation_kind, operation_key=key,
            author=request.user, request_digest=digest, **{result_field: item},
        )
    return JsonResponse({"item": _row(item, kind), "created": True}, status=201)


@never_cache
@require_POST
def update(request, slug, kind, item_id):
    _access(request)
    _kind(kind)
    if not _strict(request, set(CATALOG_SETTINGS[kind][1].Meta.fields)) or "name" not in request.POST:
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    item = _scope(request.organization, kind).filter(pk=item_id).first()
    if item is None:
        raise Http404
    form = _form(request, kind, instance=item)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    try:
        item = save_catalog_setting(
            organization=request.organization, user=request.user, member=request.tenant.member,
            kind=kind, form=form, item_id=item_id,
        )
    except ValidationError as exc:
        return JsonResponse({"errors": _errors_from_exception(exc)}, status=400)
    return JsonResponse({"item": _row(item, kind)})


@never_cache
@require_POST
def set_active(request, slug, kind, item_id):
    _access(request)
    _kind(kind)
    if not _strict(request, {"is_active"}) or set(request.POST) != {"is_active"} or request.POST["is_active"] not in ("0", "1"):
        return JsonResponse({"error": "Укажите требуемое состояние."}, status=400)
    desired = request.POST["is_active"] == "1"
    with transaction.atomic():
        Organization.objects.select_for_update().get(pk=request.organization.pk)
        item = _scope(request.organization, kind).select_for_update().filter(pk=item_id).first()
        if item is None:
            raise Http404
        if item.is_active != desired:
            item = toggle_catalog_setting(
                organization=request.organization, user=request.user, member=request.tenant.member,
                kind=kind, item_id=item_id,
            )
    return JsonResponse({"item": _row(item, kind)})
