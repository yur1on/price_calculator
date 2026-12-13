"""Tenant-only customer payments; deliberately does not recognize finance revenue."""

from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.http import Http404

from crm.models import CRMCustomerPayment, CRMEvent, CRMOrder

from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .order_services import orders_for_organization
from .services import has_financial_permission, set_financial_permission
from .staff_services import approved_master


ACCEPT_CODE = FinancialPermissionGrant.Code.ACCEPT_CUSTOMER_PAYMENT
HISTORY_CODE = FinancialPermissionGrant.Code.VIEW_PAYMENT_HISTORY
TOKEN_SALT = "tenant-customer-payment-v1"


class PaymentConflict(ValidationError):
    pass


def make_payment_operation_key(*, organization, order_id):
    return signing.dumps(
        {"organization": organization.pk, "order": order_id, "key": str(uuid4())},
        salt=TOKEN_SALT,
    )


def _verified_key(value, organization, order_id):
    if not isinstance(value, str) or len(value) > 512:
        raise ValidationError("Форма оплаты устарела. Обновите карточку.")
    try:
        payload = signing.loads(value, salt=TOKEN_SALT)
        if payload.get("organization") != organization.pk or payload.get("order") != order_id:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма оплаты устарела. Обновите карточку.")


def _amount(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Укажите допустимую сумму оплаты.")
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2 or amount > Decimal("9999999999.99"):
        raise ValidationError("Оплата должна быть больше нуля, с точностью до двух знаков.")
    return amount.quantize(Decimal("0.01"))


def require_payment_permission(*, organization, user, member, code, lock=False):
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied
    if member is None or code not in (ACCEPT_CODE, HISTORY_CODE):
        raise PermissionDenied
    memberships = OrganizationMember.objects
    if lock:
        memberships = memberships.select_for_update()
    current = memberships.filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        user__is_active=True, organization__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    if current.role == OrganizationMember.Role.MASTER:
        if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
            raise PermissionDenied
        return approved_master(organization, user, current, lock=lock)
    if current.role not in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN):
        raise PermissionDenied
    if current.role == OrganizationMember.Role.ADMIN:
        grants = FinancialPermissionGrant.objects
        if lock:
            grants = grants.select_for_update()
        if not grants.filter(member=current, code=code, is_active=True).exists():
            raise PermissionDenied
    return current


def payment_summary(*, organization, user, member, order_id, code):
    require_payment_permission(organization=organization, user=user, member=member, code=code)
    if not orders_for_organization(organization, include_annulled=True).filter(pk=order_id).exists():
        raise Http404
    order = CRMOrder.objects.only("id", "agreed_price", "final_price", "paid_amount").get(
        pk=order_id, organization=organization,
    )
    ledger_paid = CRMCustomerPayment.objects.filter(
        organization=organization, order_id=order_id,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    return {
        "due": order.amount_due,
        "paid": order.paid_amount,
        "remaining": order.payment_remaining,
        "overpayment": max(Decimal("0.00"), order.paid_amount - order.amount_due),
        "reconciled": order.paid_amount == ledger_paid,
        "final_confirmed": order.final_price is not None,
    }


def payment_history(*, organization, user, member, order_id):
    require_payment_permission(organization=organization, user=user, member=member, code=HISTORY_CODE)
    if not orders_for_organization(organization, include_annulled=True).filter(pk=order_id).exists():
        raise Http404
    return CRMCustomerPayment.objects.filter(
        organization=organization, order_id=order_id,
    ).select_related("created_by")


@transaction.atomic
def accept_customer_payment(*, organization, user, member, order_id, amount, payment_method, comment, operation_key, advance=False):
    require_payment_permission(
        organization=organization, user=user, member=member, code=ACCEPT_CODE, lock=True,
    )
    if not orders_for_organization(organization).filter(pk=order_id).exists():
        raise Http404
    order = CRMOrder.objects.select_for_update().get(pk=order_id, organization=organization)
    key = _verified_key(operation_key, organization, order_id)
    value = _amount(amount)
    if payment_method not in CRMCustomerPayment.Method.values:
        raise ValidationError("Выберите способ оплаты.")
    comment = (comment or "").strip()
    if len(comment) > 500:
        raise ValidationError("Комментарий слишком длинный.")

    previous = CRMCustomerPayment.objects.filter(organization=organization, operation_key=key).first()
    if previous is not None:
        if (previous.order_id, previous.amount, previous.payment_method, previous.comment) != (
            order_id, value, payment_method, comment,
        ):
            raise PaymentConflict("Этот запрос уже использован с другими данными. Обновите карточку.")
        return previous, False

    if order.status == CRMOrder.Status.CANCELED or (order.status == CRMOrder.Status.ISSUED and not order.is_quick):
        raise ValidationError("Оплата отменённого или выданного ремонта недоступна.")
    from .work_services import is_new_repair_order, require_new_repair_completion
    new_repair = is_new_repair_order(order)
    if advance:
        if not new_repair or order.final_price is not None or order.agreed_price <= 0:
            raise ValidationError("Предоплата доступна только после согласования предварительной стоимости нового ремонта.")
        require_new_repair_completion(order)
    elif order.final_price is None:
        raise ValidationError("Перед оплатой подтвердите итоговую стоимость ремонта.")
    if order.work_policy_version == 2 and not new_repair:
        from .repair_work_agreement_services import require_current_approval
        from .models import RepairWorkAgreement
        from .price_services import UNPAID_COMPLETION_DESCRIPTION
        has_historical_agreement = RepairWorkAgreement.objects.filter(
            organization=organization, order=order,
        ).exists()
        completed_without_advance = (
            not has_historical_agreement
            and order.status == CRMOrder.Status.READY
            and order.final_price is not None
            and CRMEvent.objects.filter(
                order=order, event_type=CRMEvent.Type.PRICE,
                description=UNPAID_COMPLETION_DESCRIPTION,
                new_value=str(order.final_price),
            ).exists()
        )
        if not completed_without_advance:
            require_current_approval(order)
    ledger_paid = CRMCustomerPayment.objects.filter(
        organization=organization, order=order,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    if order.paid_amount != ledger_paid:
        raise PaymentConflict("Старая сумма оплаты не совпадает с журналом. Требуется отдельная сверка.")
    if order.amount_due <= 0 or ledger_paid + value > order.amount_due:
        raise ValidationError("Сумма оплаты превышает остаток по ремонту.")

    payment = CRMCustomerPayment.objects.create(
        organization=organization, order=order, amount=value, payment_method=payment_method,
        created_by=user, operation_key=key, comment=comment,
    )
    new_paid = ledger_paid + value
    # QuerySet.update avoids CRMOrder.save() and all legacy finance/referral signals.
    CRMOrder.objects.filter(pk=order.pk, organization=organization).update(paid_amount=new_paid)
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.PAYMENT,
        description=f"Получена оплата {value} BYN ({payment.get_payment_method_display()}).",
        operation_key=key,
    )
    return payment, True


@transaction.atomic
def set_payment_grant(*, organization, actor, member, code, active):
    if code not in (ACCEPT_CODE, HISTORY_CODE):
        raise ValidationError("Неизвестное разрешение оплаты.")
    current = OrganizationMember.objects.select_for_update().filter(
        pk=member.pk, organization=organization,
        status=OrganizationMember.Status.APPROVED,
        role=OrganizationMember.Role.ADMIN, user__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    return set_financial_permission(
        organization=organization, actor=actor, member=current, code=code, active=active,
    )
