"""React client writes; ClientForm and the tenant service remain authoritative."""

import hashlib
import json
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from crm.forms import ClientForm

from .client_services import client_for_organization, require_client_write, save_client_for_organization
from .models import Organization, RepairClientCreationOperation


TOKEN_SALT = "repair-react-client-create-v1"


def _write_access(request):
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    require_client_write(request.tenant.member)


def _errors(form):
    return {name: [str(message) for message in messages] for name, messages in form.errors.items()}


def _client_result(client, slug, *, created=None):
    result = {"id": client.pk, "name": client.name, "phone": client.phone,
              "react_url": reverse("tenant_crm:repair_react_client_detail", kwargs={"slug": slug, "client_pk": client.pk})}
    if created is not None:
        result["created"] = created
    return result


@never_cache
@require_GET
def creation_token(request, slug):
    _write_access(request)
    return JsonResponse({"token": signing.dumps({
        "organization": request.organization.pk, "user": request.user.pk,
        "action": "client_create", "key": str(uuid4()),
    }, salt=TOKEN_SALT)})


def _verified_key(token, request):
    try:
        payload = signing.loads(token, salt=TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or payload.get("organization") != request.organization.pk or payload.get("user") != request.user.pk or payload.get("action") != "client_create":
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, KeyError, TypeError, ValueError, AttributeError):
        raise ValidationError("Форма устарела или относится к другой мастерской. Откройте её снова.")


def _payload_digest(data):
    canonical = json.dumps(sorted((name, data.getlist(name)) for name in data if name != "token"),
                           ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _valid_fields(data, *, create):
    allowed = set(ClientForm.Meta.fields)
    if create:
        allowed.add("token")
    return set(data).issubset(allowed) and all(len(data.getlist(name)) == 1 for name in data)


def create_client(request, slug):
    _write_access(request)
    if not _valid_fields(request.POST, create=True):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    try:
        key = _verified_key(request.POST.get("token", ""), request)
    except ValidationError as exc:
        return JsonResponse({"errors": {"token": exc.messages}}, status=400)
    digest = _payload_digest(request.POST)
    with transaction.atomic():
        # Serializes concurrent retries before the unique (organization, key)
        # constraint; both client and receipt commit or roll back together.
        organization = Organization.objects.select_for_update().filter(
            pk=request.organization.pk, is_active=True,
            business_type=Organization.BusinessType.DEVICE_REPAIR,
        ).first()
        if organization is None:
            raise Http404
        previous = RepairClientCreationOperation.objects.select_related("client").filter(
            organization=organization, operation_key=key,
        ).first()
        if previous:
            if previous.request_digest != digest:
                return JsonResponse({"error": "Этот ключ уже использован для других данных. Откройте новую форму."}, status=409)
            if previous.client.organization_id != organization.pk:
                raise Http404
            return JsonResponse(_client_result(previous.client, slug, created=False))
        form = ClientForm(request.POST)
        if not form.is_valid():
            return JsonResponse({"errors": _errors(form)}, status=400)
        client = save_client_for_organization(
            organization=organization, member=request.tenant.member, form=form,
        )
        RepairClientCreationOperation.objects.create(
            organization=organization, operation_key=key, client=client, request_digest=digest,
        )
    return JsonResponse(_client_result(client, slug, created=True), status=201)


def update_client(request, slug, client_pk):
    _write_access(request)
    if not _valid_fields(request.POST, create=False):
        return JsonResponse({"error": "Форма содержит неизвестные или повторяющиеся поля."}, status=400)
    current = client_for_organization(request.organization, client_pk)
    form = ClientForm(request.POST, instance=current)
    if not form.is_valid():
        return JsonResponse({"errors": _errors(form)}, status=400)
    updated = save_client_for_organization(
        organization=request.organization, member=request.tenant.member,
        form=form, pk=client_pk,
    )
    return JsonResponse(_client_result(updated, slug))
