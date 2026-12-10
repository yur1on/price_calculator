"""Tenant-only device credentials, encrypted with an installation-wide key."""

import hashlib
import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.http import Http404

from crm.models import CRMOrder

from .models import DeviceCodeKeyState, FinancialPermissionGrant, OrganizationMember, TenantDeviceCode
from .order_services import order_visible_to_member
from .services import has_financial_permission


def _key_text():
    raw_key = os.environ.get("CRM_DEVICE_CODE_KEY", "").strip()
    if raw_key:
        return raw_key
    configured_path = getattr(settings, "CRM_DEVICE_CODE_KEY_FILE", None)
    if not configured_path:
        raise ImproperlyConfigured("Ключ кодов устройств не настроен на сервере.")
    path = Path(configured_path)
    if path.is_symlink():
        raise ImproperlyConfigured("Файл ключа кодов устройств не должен быть ссылкой.")
    try:
        stat = path.stat()
        if stat.st_mode & 0o077:
            raise ImproperlyConfigured("Файл ключа кодов устройств должен быть доступен только владельцу сервера.")
        return path.read_text(encoding="ascii").strip()
    except (FileNotFoundError, OSError, UnicodeError) as exc:
        raise ImproperlyConfigured("Ключ кодов устройств недоступен на сервере.") from exc


def _cipher():
    from cryptography.fernet import Fernet

    raw_key = _key_text()
    try:
        cipher = Fernet(raw_key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise ImproperlyConfigured("Ключ кодов устройств повреждён.") from exc
    state = DeviceCodeKeyState.objects.filter(pk=1).only("key_digest").first()
    if state and state.key_digest != hashlib.sha256(raw_key.encode("ascii")).hexdigest():
        raise ImproperlyConfigured("Ключ кодов устройств не соответствует сохранённым данным.")
    return cipher


def encrypt_device_code(value):
    value = (value or "").strip()
    if not value:
        return ""
    if len(value) > 255:
        raise ValidationError("Код устройства слишком длинный.")
    return _cipher().encrypt(value.encode("utf-8")).decode("ascii")


def reveal_device_code(*, organization, user, member, order_id):
    from cryptography.fernet import InvalidToken

    order_visible_to_member(organization, user, member, order_id)
    current = OrganizationMember.objects.filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        user__is_active=True, organization__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    if current.role == OrganizationMember.Role.ADMIN and not has_financial_permission(
        member=current, code=FinancialPermissionGrant.Code.MANAGE_REPAIRS,
    ):
        raise PermissionDenied
    if current.role == OrganizationMember.Role.MASTER:
        order = CRMOrder.objects.filter(pk=order_id, organization=organization).only("employee_id").first()
        if order is None or order.employee_id != current.employee_id:
            raise Http404
    if current.role not in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER):
        raise PermissionDenied
    record = TenantDeviceCode.objects.filter(organization=organization, order_id=order_id).first()
    if record is None:
        raise Http404
    try:
        return _cipher().decrypt(record.ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ImproperlyConfigured("Не удалось расшифровать код устройства: проверьте ключ окружения.") from exc
