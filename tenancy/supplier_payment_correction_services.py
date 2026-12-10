"""Tenant-scoped, idempotent accounting corrections for supplier payments."""

import hashlib
import json
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import DecimalField, Sum
from django.db.models.functions import Coalesce
from django.http import Http404
from django.utils import timezone

from finance.models import Supplier, SupplierPayment, money

from .models import Organization, OrganizationMember, SupplierPaymentCorrection


ZERO = Decimal("0.00")
MAX_AMOUNT = Decimal("9999999999.99")
AMOUNT_FIELD = DecimalField(max_digits=14, decimal_places=2)


class CorrectionConflict(Exception):
    """The operation key or the expected effective amount is stale."""


def supplier_corrections_available():
    """Keep existing pages usable until migration 0025 reaches this database."""
    with connection.cursor() as cursor:
        return SupplierPaymentCorrection._meta.db_table in connection.introspection.table_names(cursor)


def require_correction_owner(*, organization, user, member):
    if (
        organization.business_type != Organization.BusinessType.DEVICE_REPAIR
        or not getattr(user, "is_authenticated", False)
        or not user.is_active
        or not organization.is_active
        or member is None
    ):
        raise PermissionDenied
    current = OrganizationMember.objects.filter(
        pk=member.pk, organization=organization, user=user,
        role=OrganizationMember.Role.OWNER,
        status=OrganizationMember.Status.APPROVED,
    ).first()
    if current is None:
        raise PermissionDenied
    return current


def _amount(value, label):
    try:
        result = Decimal(str(value))
        if not result.is_finite() or result != result.quantize(Decimal("0.01")):
            raise InvalidOperation
        if abs(result) > MAX_AMOUNT:
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({label: "Укажите корректную сумму с точностью до копейки."})
    return result


def correction_digest(*, payment_id, expected_amount, signed_delta, reason):
    values = {
        "payment": payment_id,
        "expected_amount": str(expected_amount),
        "signed_delta": str(signed_delta),
        "reason": reason,
    }
    return hashlib.sha256(json.dumps(
        values, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


def effective_supplier_payment_amount(payment, *, organization, through_correction_id=None):
    corrections = SupplierPaymentCorrection.objects.filter(
        organization=organization, payment=payment,
    )
    if through_correction_id is not None:
        corrections = corrections.filter(pk__lte=through_correction_id)
    adjustments = corrections.aggregate(
        total=Coalesce(Sum("signed_delta"), ZERO, output_field=AMOUNT_FIELD),
    )["total"]
    return money(payment.amount + adjustments)


@transaction.atomic
def correct_supplier_payment(
    *, organization, user, member, supplier_id, payment_id,
    expected_amount, signed_delta, reason, operation_key,
):
    require_correction_owner(organization=organization, user=user, member=member)
    if not supplier_corrections_available():
        raise ValidationError("Исправления оплат станут доступны после обновления схемы мастерской.")
    expected_amount = _amount(expected_amount, "expected_amount")
    signed_delta = _amount(signed_delta, "signed_delta")
    reason = str(reason or "").strip()
    if not reason or len(reason) > 2000:
        raise ValidationError({"reason": "Укажите причину исправления (до 2000 символов)."})
    if signed_delta == ZERO:
        raise ValidationError({"signed_delta": "Корректировка должна изменить учтённую сумму."})
    supplier = Supplier.objects.select_for_update().filter(
        pk=supplier_id, organization=organization,
    ).first()
    if supplier is None:
        raise Http404
    payment = SupplierPayment.objects.select_for_update().filter(
        pk=payment_id, organization=organization, supplier=supplier,
    ).first()
    if payment is None or (
        payment.receipt_id and payment.receipt.organization_id != organization.pk
    ):
        raise Http404
    digest = correction_digest(
        payment_id=payment.pk, expected_amount=expected_amount,
        signed_delta=signed_delta, reason=reason,
    )
    previous = SupplierPaymentCorrection.objects.filter(
        organization=organization, operation_key=operation_key,
    ).first()
    if previous is not None:
        if previous.author_id != user.pk or previous.payment_id != payment.pk or previous.request_digest != digest:
            raise CorrectionConflict("Ключ операции уже использован для других данных.")
        return previous, False, effective_supplier_payment_amount(
            payment, organization=organization, through_correction_id=previous.pk,
        )
    current = effective_supplier_payment_amount(payment, organization=organization)
    if expected_amount != current:
        raise CorrectionConflict("Учтённая сумма изменилась. Обновите данные перед исправлением.")
    if current + signed_delta < ZERO:
        raise ValidationError({"signed_delta": "Действующая учтённая сумма не может быть отрицательной."})
    if current + signed_delta > MAX_AMOUNT:
        raise ValidationError({"signed_delta": "Действующая учтённая сумма превышает допустимый предел."})
    try:
        zone = ZoneInfo(organization.time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationError("Часовой пояс организации не задан корректно.")
    row = SupplierPaymentCorrection(
        organization=organization, payment=payment, author=user,
        effective_date=timezone.localtime(timezone.now(), zone).date(),
        reason=reason, signed_delta=signed_delta,
        operation_key=operation_key, request_digest=digest,
    )
    row.full_clean()
    row.save()
    return row, True, money(current + signed_delta)
