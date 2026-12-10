"""Factual work notes, independent of priced work and financial calculations."""

import hashlib
import json
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import connection, transaction

from crm.models import CRMOrder, CRMWorkItem
from .lifecycle_services import _locked_order
from .models import Organization, RepairTask, RepairWorkLog
from .work_services import is_new_repair_order, require_work_writer


class WorkLogConflict(ValidationError):
    pass


def work_log_schema_ready():
    return RepairWorkLog._meta.db_table in connection.introspection.table_names()


@transaction.atomic
def work_log_rows(*, organization, user, member, order_id):
    writer = require_work_writer(organization=organization, user=user, member=member)
    _locked_order(organization, order_id, writer)
    return RepairWorkLog.objects.filter(organization=organization, order_id=order_id).select_related("author").order_by("created_at", "pk")


@transaction.atomic
def add_repair_work_log(*, organization, user, member, order_id, description, operation_key,
                        task_id=None, price_item_id=None):
    Organization.objects.select_for_update().get(pk=organization.pk)
    writer = require_work_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    if is_new_repair_order(order):
        raise ValidationError("Результат сохраняется в работе новой системы.")
    description = (description or "").strip()
    if not description or len(description) > 2000:
        raise ValidationError("Описание работы должно содержать от 1 до 2000 символов.")
    try:
        key = UUID(str(operation_key))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Некорректный ключ операции.")
    task = None
    if task_id is not None:
        task = RepairTask.objects.filter(pk=task_id, organization=organization, order=order).first()
        if task is None or order.work_policy_version != 2 or task.state == RepairTask.State.CANCELED:
            raise ValidationError("Задача не относится к этому ремонту или отменена.")
    price_item = None
    if price_item_id not in (None, ""):
        try:
            price_item_id = int(price_item_id)
        except (TypeError, ValueError):
            raise ValidationError("Некорректная ценовая позиция.")
        price_item = CRMWorkItem.objects.filter(pk=price_item_id, order=order).first()
        if price_item is None or (task is not None and task.price_item_id != price_item.pk):
            raise ValidationError("Ценовая позиция не относится к этой работе и ремонту.")
    checked = [organization.pk, order.pk, user.pk, description]
    if task is not None:
        checked.append(task.pk)
    if price_item is not None:
        checked.append(["price_item", price_item.pk])
    digest = hashlib.sha256(json.dumps(checked, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    previous = RepairWorkLog.objects.filter(organization=organization, operation_key=key).first()
    if previous:
        if previous.request_digest != digest or previous.author_id != user.pk or previous.order_id != order.pk:
            raise WorkLogConflict("Ключ операции уже использован с другими данными.")
        return previous, False
    if order.status in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        raise ValidationError("После выдачи или отмены ремонта записи добавлять нельзя.")
    item = RepairWorkLog.objects.create(
        organization=organization, order=order, task=task, price_item=price_item, description=description,
        author=user, operation_key=key, request_digest=digest,
    )
    return item, True
