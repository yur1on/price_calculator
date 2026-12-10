"""One atomic checkout using the existing tenant price, payment and issue services."""

from decimal import Decimal

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404

from crm.models import CRMEvent, CRMOrder

from .issue_services import issue_tenant_order, require_issue_permission
from .models import OrganizationMember
from .payment_services import accept_customer_payment
from .price_services import _price, confirm_final_price


WARRANTY_PRINT_SALT = "tenant-issued-warranty-print-v1"


def warranty_print_token(*, organization, order_id):
    """Short-lived proof that this tenant order has an issue event."""
    event = CRMEvent.objects.filter(
        order_id=order_id, order__organization=organization,
        order__status=CRMOrder.Status.ISSUED, event_type=CRMEvent.Type.ISSUE,
    ).order_by("-pk").first()
    if event is None:
        raise ValidationError("Гарантийный талон станет доступен после выдачи.")
    return signing.dumps(
        {"organization": organization.pk, "order": order_id, "event": event.pk},
        salt=WARRANTY_PRINT_SALT,
    )


def may_auto_print_warranty(*, organization, order_id, token):
    if not token or len(token) > 512:
        return False
    try:
        payload = signing.loads(token, salt=WARRANTY_PRINT_SALT, max_age=120)
    except signing.BadSignature:
        return False
    if not isinstance(payload, dict):
        return False
    return (
        payload.get("organization") == organization.pk
        and payload.get("order") == order_id
        and CRMEvent.objects.filter(
            pk=payload.get("event"), order_id=order_id,
            order__organization=organization, order__status=CRMOrder.Status.ISSUED,
            event_type=CRMEvent.Type.ISSUE,
        ).exists()
    )


@transaction.atomic
def checkout_tenant_order(*, organization, user, member, order_id, final_price,
                          expected_agreed, payment_now, payment_method, free_reason,
                          final_key, payment_key, issue_key, confirmed,
                          expected_warranty_days):
    writer = require_issue_permission(organization=organization, user=user, member=member, lock=True)
    order = CRMOrder.objects.select_for_update().filter(
        pk=order_id, organization=organization,
    ).first()
    if order is None:
        raise Http404
    # An issued order can only pass through the idempotent service checks below.
    if order.status not in (CRMOrder.Status.READY, CRMOrder.Status.ISSUED):
        raise ValidationError("Выдача доступна только для ремонта «Готово к выдаче».")
    if order.status == CRMOrder.Status.READY and str(order.warranty_days) != str(expected_warranty_days):
        raise ValidationError("Срок гарантии изменился. Обновите карточку перед выдачей.")
    if not confirmed:
        raise ValidationError("Подтвердите оплату и выдачу ремонта клиенту.")
    amount = _price(final_price)
    payment = _price(payment_now)
    if writer.role == OrganizationMember.Role.MASTER and (
        order.final_price is None or payment != Decimal("0.00")
        or order.paid_amount != order.amount_due
    ):
        raise ValidationError("Мастер может выдать ремонт после отдельного подтверждения цены и полной оплаты.")

    if order.final_price is None:
        confirm_final_price(
            organization=organization, user=user, member=member, order_id=order_id,
            expected_agreed=expected_agreed, final_price=amount, operation_key=final_key,
        )
    elif order.final_price != amount:
        raise ValidationError("Итоговая стоимость уже подтверждена и не может быть изменена при выдаче.")
    elif final_key:
        # On retry, verify that the original confirmation key and amount match.
        from .price_services import FINAL_TOKEN_SALT
        from django.core import signing
        from uuid import UUID
        try:
            payload = signing.loads(final_key, salt=FINAL_TOKEN_SALT, max_age=7200)
            if payload.get("organization") != organization.pk or payload.get("order") != order_id:
                raise ValueError
            key = UUID(payload["key"])
        except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
            raise ValidationError("Форма итоговой стоимости устарела. Обновите карточку.")
        if CRMEvent.objects.filter(order=order, event_type=CRMEvent.Type.PRICE,
                                   operation_key=key, description="Итоговая стоимость подтверждена.",
                                   new_value=str(amount)).exists():
            confirm_final_price(
                organization=organization, user=user, member=member, order_id=order_id,
                expected_agreed=expected_agreed, final_price=amount, operation_key=final_key,
            )
        else:
            raise ValidationError("Этот запрос подтверждения цены уже не действует. Обновите карточку.")

    if payment > Decimal("0.00"):
        accept_customer_payment(
            organization=organization, user=user, member=member, order_id=order_id,
            amount=payment, payment_method=payment_method, comment="",
            operation_key=payment_key,
        )
    _, changed = issue_tenant_order(
        organization=organization, user=user, member=member, order_id=order_id,
        free_reason=free_reason, operation_key=issue_key, confirmed=True,
    )
    return changed
