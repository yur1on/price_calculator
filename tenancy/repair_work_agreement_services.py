"""Immutable customer-approved work scope for version 2 tenant repairs."""

import hashlib
import json
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from crm.models import CRMCustomerPayment, CRMEvent, CRMOrder, CRMWorkItem

from .lifecycle_services import _locked_order
from .models import Organization, RepairTask, RepairWorkAgreement
from .price_services import (
    _price, change_agreed_price, make_price_operation_key, require_price_manager,
)


class WorkAgreementConflict(ValidationError):
    """The submitted operation or scope no longer matches its checked data."""


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _key(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("Укажите корректный UUID ключа согласования.")


def latest_agreement(order):
    return RepairWorkAgreement.objects.filter(order=order, organization_id=order.organization_id).order_by("-version").first()


def scope_snapshot(order, *, latest=None):
    """Only client-facing scope; execution state, results and stock never affect the price hash."""
    if latest is None:
        latest = latest_agreement(order)
    frozen = order.final_price is not None or bool(order.paid_amount) or CRMCustomerPayment.objects.filter(order=order).exists()
    frozen_ids = {line["task_id"] for line in latest.scope} if frozen and latest else None
    tasks = list(RepairTask.objects.filter(
        organization_id=order.organization_id, order=order,
    ).select_related("price_item").order_by("pk"))
    priced_ids = set(CRMWorkItem.objects.filter(order=order).values_list("pk", flat=True))
    linked_ids = {task.price_item_id for task in tasks if task.state != RepairTask.State.CANCELED and task.price_item_id}
    if priced_ids != linked_ids:
        raise ValidationError("Свяжите каждую ценовую позицию с действующей задачей перед согласованием.")
    scope = []
    for task in tasks:
        if task.state == RepairTask.State.CANCELED:
            continue
        if frozen_ids is not None and task.pk not in frozen_ids and task.price_item_id is None:
            # Later free factual work does not rewrite an already fixed client obligation.
            continue
        if not task.is_required and task.price_item_id is None:
            continue
        item = task.price_item
        scope.append({
            "task_id": task.pk, "title": task.title,
            "plan_description": task.plan_description, "is_required": task.is_required,
            "price_item_id": item.pk if item else None,
            "price_name": item.name if item else None,
            "quantity": str(item.quantity) if item else None,
            "unit_price": str(item.unit_price) if item else None,
            "line_total": str(item.total) if item else "0.00",
        })
    return scope


def current_approval(order):
    latest = latest_agreement(order)
    scope = scope_snapshot(order, latest=latest)
    digest = _hash(scope)
    if latest is None:
        return None, scope, digest, "unapproved"
    state = "approved" if latest.scope_hash == digest and latest.amount == order.agreed_price else "pending"
    return latest, scope, digest, state


def require_current_approval(order):
    agreement, scope, _, state = current_approval(order)
    if agreement is None:
        raise ValidationError("Сначала согласуйте состав работ и стоимость ремонта.")
    if state != "approved":
        raise ValidationError("Состав или стоимость работ изменились. Требуется новое согласование.")
    return agreement, scope


def free_ready_without_agreement(order):
    """A confirmed zero-price completion needs no invented priced task."""
    return bool(
        order.work_policy_version == 2
        and order.status == CRMOrder.Status.READY
        and order.agreed_price == 0
        and not order.work_items.filter(unit_price__gt=0).exists()
        and CRMEvent.objects.filter(
            order=order, event_type=CRMEvent.Type.STATUS,
            workflow_to_system=CRMOrder.Status.READY,
            description__startswith="Ремонт завершён.",
        ).exists()
    )


def require_ready_work(order):
    """The system READY and ISSUE services call this under the order lock."""
    _, scope = require_current_approval(order)
    mandatory_ids = [line["task_id"] for line in scope if line["is_required"]]
    if RepairTask.objects.filter(pk__in=mandatory_ids).exclude(state=RepairTask.State.DONE).exists():
        raise ValidationError("Перед готовностью завершите все обязательные согласованные работы.")
    if not RepairTask.objects.filter(
        organization_id=order.organization_id, order=order, state=RepairTask.State.DONE,
        results__isnull=False, result_kind__in=RepairTask.ResultKind.values,
    ).exists():
        raise ValidationError("Перед готовностью зафиксируйте результат выполненной работы или диагностики.")


@transaction.atomic
def agreement_preview(*, organization, user, member, order_id):
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    writer = require_price_manager(organization=organization, user=user, member=member)
    order = _locked_order(organization, order_id, writer, allow_unassigned_master=True)
    from .work_services import is_new_repair_order
    if is_new_repair_order(order):
        raise ValidationError("Согласование этого ремонта выполняется в новой карточке.")
    if order.work_policy_version != 2:
        raise ValidationError("Для этого ремонта действует прежний порядок согласования.")
    try:
        agreement, scope, digest, state = current_approval(order)
        scope_error = None
    except ValidationError as exc:
        agreement = latest_agreement(order)
        scope, digest, state = [], "", "pending"
        scope_error = exc.messages[0]
    return {
        "state": state, "scope_hash": digest, "scope": scope,
        "scope_error": scope_error,
        "approved_scope": agreement.scope if agreement else [],
        "current_agreed_price": str(order.agreed_price),
        "approved_version": agreement.version if agreement else None,
        "approved_amount": str(agreement.amount) if agreement else None,
        "approved_at": agreement.approved_at.isoformat() if agreement else None,
    }


@transaction.atomic
def approve_work_scope(*, organization, user, member, order_id, expected_scope_hash,
                       amount, note, operation_key):
    Organization.objects.select_for_update().get(pk=organization.pk)
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    writer = require_price_manager(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer, allow_unassigned_master=True)
    if order.work_policy_version != 2:
        raise ValidationError("Для этого ремонта действует прежний порядок согласования.")
    amount = _price(amount)
    note = (note or "").strip()
    if not note or len(note) > 500:
        raise ValidationError("Укажите основание согласования длиной до 500 символов.")
    if not isinstance(expected_scope_hash, str) or len(expected_scope_hash) != 64:
        raise ValidationError("Обновите состав работ перед согласованием.")
    key = _key(operation_key)
    request_digest = _hash([organization.pk, order.pk, user.pk, expected_scope_hash, str(amount), note])
    previous = RepairWorkAgreement.objects.filter(organization=organization, operation_key=key).first()
    if previous is not None:
        if previous.request_digest != request_digest:
            raise WorkAgreementConflict("Ключ согласования уже использован с другими данными.")
        return previous, False
    if order.status in (CRMOrder.Status.READY, CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        raise ValidationError("После готовности, выдачи или отмены состав работ согласовать нельзя.")
    agreement, scope, digest, state = current_approval(order)
    if digest != expected_scope_hash:
        raise WorkAgreementConflict("Состав работ изменился. Обновите предложение.")
    if not scope:
        raise ValidationError("Добавьте задачу перед согласованием работ.")
    if state == "approved" and agreement.amount == amount:
        raise ValidationError("Этот состав и стоимость уже согласованы.")
    if (order.paid_amount or CRMCustomerPayment.objects.filter(order=order).exists()
            or order.final_price is not None):
        raise ValidationError("После подтверждения итоговой цены или первого платежа новое согласование недоступно.")
    if amount != order.agreed_price:
        change_agreed_price(
            organization=organization, user=user, member=member, order_id=order.pk,
            expected_price=order.agreed_price, new_price=amount, reason=note,
            operation_key=make_price_operation_key(organization=organization, order_id=order.pk),
            scope_approval=True,
        )
        order.agreed_price = amount
    result = RepairWorkAgreement.objects.create(
        organization=organization, order=order, version=1 if agreement is None else agreement.version + 1,
        amount=amount, scope=scope, scope_hash=digest, note=note, author=user,
        operation_key=key, request_digest=request_digest,
    )
    return result, True
