"""Atomic final-price confirmation and READY transition for the React repair flow."""

from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from crm.models import CRMCustomerPayment, CRMEvent, CRMOrder

from .lifecycle_services import _locked_order, change_tenant_status
from .manual_part_costs import can_record_manual_parts, clean_manual_parts, manual_parts_for_order, record_manual_parts
from .price_services import PriceConflict, _price, confirm_final_price, require_price_manager


@transaction.atomic
def complete_priced_order(*, organization, user, member, order_id, expected_agreed,
                          final_price, price_operation_key, status_operation_key,
                          workflow_revision, workflow_status_id=None, completion_result="",
                          completion_reason="", free_confirmed=False, work_log_id=None,
                          expected_works_total=None, manual_parts_payload=None):
    """Keep price and status in one transaction; earlier work/stock POSTs stay separate."""
    writer = require_price_manager(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    expected = _price(expected_agreed)
    if expected != order.agreed_price:
        raise PriceConflict("Согласованная стоимость изменилась. Обновите карточку.")
    try:
        status_key = UUID(str(status_operation_key))
        if workflow_revision is None:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("Ключ завершения или ревизия заказа некорректны.")
    manual_parts = clean_manual_parts(manual_parts_payload)
    if manual_parts and not can_record_manual_parts(organization, writer):
        raise PermissionDenied
    previous = CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.STATUS, operation_key=status_key,
    ).exists()
    if previous and manual_parts != manual_parts_for_order(order.pk, organization, status_key):
        raise PriceConflict("Ключ завершения уже использован с другим списком покупок без склада.")
    if manual_parts and not previous and order.status == CRMOrder.Status.READY:
        raise PriceConflict("Ремонт уже завершён. Покупки по этому запросу не сохранены.")
    if expected_works_total is None:
        amount = _price(final_price)
    else:
        if final_price is not None:
            raise ValidationError("Передайте только один способ подтверждения стоимости.")
        amount = _price(order.works_total)
        if amount != _price(expected_works_total):
            raise PriceConflict("Итог по работам изменился. Обновите карточку перед завершением.")
    payments_exist = bool(order.paid_amount) or CRMCustomerPayment.objects.filter(
        organization=organization, order=order,
    ).exists()
    if payments_exist and amount != order.agreed_price:
        raise ValidationError("После предоплаты итоговая стоимость должна совпадать с согласованной. Для изменения требуется отдельная корректировка.")
    if order.final_price is None:
        confirm_final_price(
            organization=organization, user=user, member=member, order_id=order_id,
            expected_agreed=expected_agreed, final_price=amount,
            operation_key=price_operation_key, free_confirmed=free_confirmed,
            work_log_id=work_log_id, unpaid_completion=not payments_exist,
        )
    elif order.final_price != amount:
        raise PriceConflict("Итоговая стоимость уже подтверждена в другой сумме. Обновите карточку.")
    order, changed = change_tenant_status(
        organization=organization, user=user, member=member, pk=order_id,
        new_status=CRMOrder.Status.READY, workflow_status_id=workflow_status_id,
        workflow_revision=workflow_revision, operation_key=status_operation_key,
        completion_result=completion_result, completion_reason=completion_reason,
        completion_confirmed=True, require_saved=True,
    )
    if changed and not previous:
        record_manual_parts(order=order, user=user, operation_key=status_key, parts=manual_parts)
    return order, changed
