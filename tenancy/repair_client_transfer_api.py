"""Owner-controlled import and export for DEVICE_REPAIR workshop data."""

import json

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from .client_export import download_clients
from .client_services import save_client_for_organization
from .client_transfer import import_plan, read_file, report, suggested_mapping, validate_mapping
from .models import Organization, OrganizationMember, RepairClientCreationOperation


PREVIEW_SALT = "repair-client-import-preview-v1"


def _owner(request, *, lock=False):
    organization = request.organization
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    members = OrganizationMember.objects
    if lock:
        members = members.select_for_update()
    member = members.filter(
        pk=request.tenant.member.pk, organization=organization, user=request.user,
        role=OrganizationMember.Role.OWNER, status=OrganizationMember.Status.APPROVED,
        user__is_active=True, organization__is_active=True,
    ).first()
    if member is None:
        raise PermissionDenied
    return member


def _read(request, *fields):
    if (
        set(request.FILES) != {"file"} or len(request.FILES.getlist("file")) != 1
        or set(request.POST) != set(fields)
        or any(len(request.POST.getlist(field)) != 1 for field in fields)
    ):
        raise ValidationError("Проверьте файл и параметры импорта.")
    return read_file(request.FILES["file"])


def _error(exc):
    return JsonResponse({"error": " ".join(exc.messages)}, status=400)


def _signature(request, file_hash, mapping):
    return {"workshop": request.organization.pk, "owner": request.user.pk,
            "file": file_hash, "mapping": mapping}


@never_cache
@require_POST
def scan(request, slug):
    _owner(request)
    try:
        headers, records, _ = _read(request)
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({"headers": headers, "row_count": len(records), "mapping": suggested_mapping(headers)})


@never_cache
@require_POST
def preview(request, slug):
    _owner(request)
    try:
        headers, records, file_hash = _read(request, "mapping")
        mapping = validate_mapping(request.POST["mapping"], len(headers))
    except ValidationError as exc:
        return _error(exc)
    rows = import_plan(request.organization, records, mapping)
    conflicts = {str(row.number): row.conflict for row in rows if row.state == "conflict"}
    token = signing.dumps({**_signature(request, file_hash, mapping), "conflicts": conflicts},
                          salt=PREVIEW_SALT, compress=True)
    return JsonResponse({**report(rows), "preview_token": token})


def _confirmed_preview(request, file_hash, mapping):
    try:
        signed = signing.loads(request.POST["preview_token"], salt=PREVIEW_SALT, max_age=1800)
        conflicts = signed.pop("conflicts")
        approvals = json.loads(request.POST["approvals"])
        if (signed != _signature(request, file_hash, mapping) or not isinstance(approvals, list)
                or any(type(number) is not int or str(number) not in conflicts for number in approvals)):
            raise ValueError
        return conflicts, set(approvals)
    except (signing.BadSignature, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValidationError("Предпросмотр устарел или файл изменился. Проверьте строки заново.") from exc


@never_cache
@require_POST
def apply(request, slug):
    _owner(request)
    try:
        headers, records, file_hash = _read(request, "mapping", "preview_token", "approvals")
        mapping = validate_mapping(request.POST["mapping"], len(headers))
        conflicts, approvals = _confirmed_preview(request, file_hash, mapping)
    except ValidationError as exc:
        return _error(exc)

    with transaction.atomic():
        organization = Organization.objects.select_for_update().filter(
            pk=request.organization.pk, is_active=True, business_type=Organization.BusinessType.DEVICE_REPAIR,
        ).first()
        if organization is None:
            raise PermissionDenied
        member = _owner(request, lock=True)
        rows = import_plan(organization, records, mapping)
        for row in rows:
            if row.state not in {"ready", "conflict"}:
                continue
            previous_conflict = conflicts.get(str(row.number))
            if previous_conflict is not None and row.number not in approvals:
                row.state, row.message = "skipped", "Совпадение номера не было подтверждено."
                continue
            if row.state == "conflict" and row.conflict != previous_conflict:
                row.state, row.message = "changed", "Совпадения изменились. Обновите предпросмотр и проверьте строку."
                continue
            client = save_client_for_organization(organization=organization, member=member, form=row.form)
            RepairClientCreationOperation.objects.create(
                organization=organization, client=client, operation_key=row.key, request_digest=row.digest,
            )
            row.state, row.message = "created", "Клиент добавлен."
    return JsonResponse(report(rows))


@never_cache
@require_GET
def export(request, slug):
    _owner(request)
    return download_clients(request.organization)


@transaction.non_atomic_requests
@never_cache
@require_GET
def history_export(request, slug):
    _owner(request)
    return download_clients(request.organization, include_history=True)
