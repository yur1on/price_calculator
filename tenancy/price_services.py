"""Tenant-only agreement changes, without legacy finance or notification hooks."""

from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum

from crm.models import CRMCustomerPayment, CRMEvent, CRMOrder, CRMWorkItem
from finance.models import RepairFinance, StockReceipt

from .lifecycle_services import _locked_order, require_lifecycle_writer
from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .order_services import order_visible_to_member
from .services import set_financial_permission


PRICE_CODE = FinancialPermissionGrant.Code.MANAGE_AGREED_PRICE
TOKEN_SALT = "tenant-agreed-price-v1"
FINAL_TOKEN_SALT = "tenant-final-price-v1"
UNPAID_COMPLETION_DESCRIPTION = "Итоговая стоимость подтверждена при завершении ремонта без предоплаты."


class PriceConflict(ValidationError):
    """An opened form no longer matches the authoritative order or operation."""


def make_final_price_operation_key(*, organization, order_id):
    return signing.dumps(
        {"organization": organization.pk, "order": order_id, "key": str(uuid4())},
        salt=FINAL_TOKEN_SALT,
    )


@transaction.atomic
def confirm_final_price(*, organization, user, member, order_id, expected_agreed,
                        final_price, operation_key, free_confirmed=False, work_log_id=None,
                        unpaid_completion=False):
    # Stock installation locks the order before creating finance (which takes
    # FK locks on organization/user rows). Do not lock membership's joined rows
    # before the order; revalidate and lock the permission after acquiring it.
    writer = require_price_manager(organization=organization, user=user, member=member)
    order = _locked_order(organization, order_id, writer, allow_unassigned_master=True)
    from .work_services import require_new_repair_completion
    require_new_repair_completion(order)
    require_price_manager(organization=organization, user=user, member=member, lock=True)
    try:
        payload = signing.loads(operation_key, salt=FINAL_TOKEN_SALT, max_age=7200)
        if payload.get("organization") != organization.pk or payload.get("order") != order_id:
            raise ValueError
        key = UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма итоговой стоимости устарела. Обновите карточку.")
    amount = _price(final_price)
    expected = _price(expected_agreed)
    completion_description = (UNPAID_COMPLETION_DESCRIPTION if unpaid_completion
                              else "Итоговая стоимость подтверждена.")
    log_key = str(work_log_id or "")
    if amount == 0 and free_confirmed is True and (
        not log_key.isdigit() or len(log_key) > 19 or int(log_key) > 9223372036854775807
    ):
        raise ValidationError("Укажите сохранённый результат бесплатного ремонта.")
    free_marker = f"free-work-log:{int(log_key)}" if amount == 0 and free_confirmed is True else ""
    if free_marker:
        _locked_order(organization, order_id, writer)
    previous = CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.PRICE, operation_key=key,
    ).first()
    if previous is not None:
        if (previous.description != completion_description
                or previous.new_value != str(amount) or previous.old_value != free_marker):
            raise PriceConflict("Этот запрос уже использован с другими данными. Обновите карточку.")
        return order, False
    if order.status in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        raise ValidationError("Стоимость выданного или отменённого ремонта менять нельзя.")
    if order.final_price is not None:
        raise ValidationError("Итоговая стоимость уже подтверждена.")
    from .work_services import is_new_repair_order
    if order.work_policy_version == 2 and not is_new_repair_order(order):
        from .repair_work_agreement_services import free_ready_without_agreement, require_current_approval
        from .models import RepairWorkAgreement
        has_agreement = RepairWorkAgreement.objects.filter(organization=organization, order=order).exists()
        if unpaid_completion and (order.paid_amount or CRMCustomerPayment.objects.filter(
            organization=organization, order=order,
        ).exists()):
            raise ValidationError("После предоплаты действует ранее согласованная сумма. Изменение требует отдельной корректировки.")
        if amount == 0 and free_confirmed is True and not free_ready_without_agreement(order):
            from .models import RepairTask, RepairWorkAgreement, RepairWorkLog
            # Free completion is an explicit alternative to a paid proposal,
            # bound to this actor's factual entry and the order they can finish.
            _locked_order(organization, order_id, writer)
            if order.status == CRMOrder.Status.READY or CRMOrder.Status.READY not in order.allowed_next_statuses:
                raise ValidationError("Бесплатное завершение недоступно на текущем этапе ремонта.")
            if order.agreed_price != 0 or not RepairWorkLog.objects.filter(
                pk=int(log_key), organization=organization, order=order, author=user,
            ).exists():
                raise ValidationError("Для бесплатного ремонта запишите фактический результат и явно подтвердите 0 BYN.")
            if CRMWorkItem.objects.filter(order=order, unit_price__gt=0).exists() or RepairTask.objects.filter(
                organization=organization, order=order, price_item__unit_price__gt=0,
            ).exists():
                raise ValidationError("Платные позиции требуют согласования; бесплатное завершение недоступно.")
            latest = RepairWorkAgreement.objects.filter(
                organization=organization, order=order,
            ).order_by("-version").first()
            if latest is not None:
                # A changed or paid proposal cannot be silently replaced by zero.
                require_current_approval(order)
                if latest.amount != 0:
                    raise ValidationError("Платное предложение нельзя обнулить без отдельного согласования.")
            if order.paid_amount or CRMCustomerPayment.objects.filter(organization=organization, order=order).exists():
                raise ValidationError("Ремонт с оплатой нельзя обнулить без отдельного возврата или перерасчёта.")
        elif unpaid_completion and not has_agreement:
            # This records the final amount, never client consent. Existing
            # agreements keep their full scope and amount checks.
            if not CRMOrder.Status.READY in order.allowed_next_statuses:
                raise ValidationError("Завершение недоступно на текущем этапе ремонта.")
        elif not (amount == 0 and free_ready_without_agreement(order)):
            agreement, _ = require_current_approval(order)
            if amount != agreement.amount:
                raise ValidationError("Итоговая стоимость должна соответствовать согласованному предложению.")
    if order.agreed_price != expected:
        raise PriceConflict("Согласованная стоимость изменилась. Обновите карточку.")
    ledger = CRMCustomerPayment.objects.filter(
        organization=organization, order=order,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    if ledger != order.paid_amount:
        raise PriceConflict("Сумма оплаты не совпадает с журналом. Требуется сверка.")
    if amount < ledger:
        raise ValidationError("Итоговая стоимость не может быть меньше уже оплаченной суммы.")
    if order.finance_repair_id:
        finance = RepairFinance.objects.select_for_update().filter(
            pk=order.finance_repair_id, organization=organization,
            employee_id=order.employee_id,
        ).first()
        if finance is None:
            raise PriceConflict("Финансовая запись ремонта требует отдельной сверки стоимости.")
        if finance.payroll_snapshots.exists():
            raise ValidationError("Стоимость ремонта из закрытого расчёта зарплаты менять нельзя.")
        has_parts = order.part_usages.exists()
        if has_parts and order.part_usages.exclude(finance_repair_id=finance.pk).exists():
            raise PriceConflict("Связь склада с финансами требует отдельной сверки стоимости.")
        # A stock installation may have created finance before the first final
        # confirmation. Only its original, still-reconciled price can be synced.
        sync_after_parts = has_parts and finance.revenue == order.agreed_price
        if finance.revenue != amount and not sync_after_parts:
            raise PriceConflict("Финансовая запись ремонта требует отдельной сверки стоимости.")
        if sync_after_parts and (order.paid_amount or CRMCustomerPayment.objects.filter(
            organization=organization, order=order,
        ).exists()):
            raise ValidationError("После оплаты итоговую стоимость менять нельзя.")
    elif order.part_usages.exists():
        raise PriceConflict("Связь склада с финансами требует отдельной сверки стоимости.")
    CRMOrder.objects.filter(pk=order.pk, organization=organization).update(final_price=amount)
    if order.finance_repair_id and sync_after_parts and finance.revenue != amount:
        finance.revenue = amount
        finance.save(update_fields=["revenue", "repair_margin", "master_salary", "workshop_profit"])
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.PRICE,
        description=completion_description,
        old_value=free_marker, new_value=str(amount), operation_key=key,
    )
    order.final_price = amount
    return order, True


def make_price_operation_key(*, organization, order_id):
    return signing.dumps(
        {"organization": organization.pk, "order": order_id, "key": str(uuid4())},
        salt=TOKEN_SALT,
    )


def _verified_key(value, organization, order_id):
    if not isinstance(value, str) or len(value) > 512:
        raise ValidationError("Форма устарела или относится к другой мастерской. Обновите карточку.")
    try:
        # Keep an operation key verifiable for later retries; revocation and
        # tenant authority are checked afresh before looking up the event.
        payload = signing.loads(value, salt=TOKEN_SALT)
        if not isinstance(payload, dict) or payload.get("organization") != organization.pk or payload.get("order") != order_id:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма устарела или относится к другой мастерской. Обновите карточку.")


def _price(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Укажите допустимую сумму.")
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2 or amount > Decimal("9999999999.99"):
        raise ValidationError("Сумма должна быть неотрицательной, с точностью до двух знаков.")
    return amount.quantize(Decimal("0.01"))


def require_price_manager(*, organization, user, member, lock=False):
    current = require_lifecycle_writer(organization=organization, user=user, member=member, lock=lock)
    if current.role == OrganizationMember.Role.OWNER:
        return current
    if current.role == OrganizationMember.Role.MASTER:
        if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
            raise PermissionDenied
        return current
    if current.role != OrganizationMember.Role.ADMIN:
        raise PermissionDenied
    grants = FinancialPermissionGrant.objects
    if lock:
        grants = grants.select_for_update()
    if not grants.filter(member=current, code=PRICE_CODE, is_active=True).exists():
        raise PermissionDenied
    return current


def price_events_for_member(*, organization, user, member, order_id):
    require_price_manager(organization=organization, user=user, member=member)
    order_visible_to_member(organization, user, member, order_id)
    return CRMEvent.objects.filter(
        order_id=order_id, order__organization=organization,
        event_type=CRMEvent.Type.PRICE,
    ).select_related("author")


def price_block_reason(order):
    if order.status in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        return "Стоимость выданного или отменённого ремонта менять нельзя."
    if order.work_policy_version == 2 and order.status == CRMOrder.Status.READY:
        return "После готовности стоимость ремонта менять нельзя."
    if order.final_price is not None or order.paid_amount != Decimal("0.00"):
        return "Стоимость нельзя менять после фиксации итоговой суммы или оплаты."
    if order.finance_repair_id or order.part_usages.exists():
        return "Ремонт уже связан с финансами или складской операцией."
    # This free-text receipt field is not a reliable relation in general; an
    # exact match is nevertheless a reason to fail closed, never to infer safety.
    if StockReceipt.objects.filter(organization_id=order.organization_id, order_number=order.number).exists():
        return "Для номера ремонта уже зарегистрировано поступление на склад."
    return ""


@transaction.atomic
def change_agreed_price(*, organization, user, member, order_id, expected_price, new_price, reason, operation_key,
                        scope_approval=False):
    writer = require_price_manager(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer, allow_unassigned_master=True)
    from .work_services import require_new_repair_completion
    require_new_repair_completion(order)
    key = _verified_key(operation_key, organization, order_id)
    expected = _price(expected_price)
    new = _price(new_price)
    reason = (reason or "").strip()
    if not reason or len(reason) > 500:
        raise ValidationError("Укажите причину изменения длиной не более 500 символов.")

    previous = CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.PRICE, operation_key=key,
    ).first()
    if previous is not None:
        if previous.old_value != str(expected) or previous.new_value != str(new) or previous.description != reason:
            raise PriceConflict("Этот запрос уже использован с другими данными. Обновите карточку.")
        return order, False

    if order.work_policy_version == 2 and not scope_approval:
        raise ValidationError("Для этого ремонта согласуйте стоимость вместе с составом работ.")

    blocked = price_block_reason(order)
    if blocked:
        raise ValidationError(blocked)
    if order.agreed_price != expected:
        raise PriceConflict("Стоимость была изменена другим сотрудником. Обновите карточку и повторите действие.")
    if new == expected:
        raise ValidationError("Согласованная стоимость не изменилась.")

    CRMOrder.objects.filter(pk=order.pk, organization=organization).update(agreed_price=new)
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.PRICE,
        description=reason, old_value=str(expected), new_value=str(new),
        operation_key=key,
    )
    order.agreed_price = new
    return order, True


@transaction.atomic
def set_price_grant(*, organization, actor, member, active):
    current = OrganizationMember.objects.select_for_update().filter(
        pk=member.pk, organization=organization,
        status=OrganizationMember.Status.APPROVED,
        role=OrganizationMember.Role.ADMIN, user__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    return set_financial_permission(
        organization=organization, actor=actor, member=current,
        code=PRICE_CODE, active=active,
    )
