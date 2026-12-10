from django.db.models import F, Q
"""Version 2 tenant repair tasks. Task writes never post money or move stock."""

import hashlib
import json
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from crm.models import CRMCustomerPayment, CRMOrder, CRMOrderPartUsage, CRMWorkItem
from finance.models import Employee

from .lifecycle_services import _locked_order
from .models import Organization, OrganizationMember, RepairTask, RepairTaskEvent, RepairTaskPartLink
from .repair_work_log_services import add_repair_work_log
from .work_services import is_new_repair_order, require_work_writer


class TaskOperationConflict(ValidationError):
    """A key was reused with different checked data."""


def _key(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("Укажите корректный UUID ключа операции.")


def _digest(*, organization, order_id, user, action, task_id, revision, payload):
    checked = [organization.pk, order_id, user.pk, action, task_id, revision, payload]
    return hashlib.sha256(json.dumps(checked, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _snapshot(task):
    return {
        "id": task.pk, "order_id": task.order_id, "title": task.title,
        "plan_description": task.plan_description, "executor_id": task.executor_id,
        "is_required": task.is_required, "state": task.state,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "result_kind": task.result_kind,
        "revision": task.revision, "price_item_id": task.price_item_id,
    }


def _context(*, organization, user, member, order_id):
    Organization.objects.select_for_update().get(pk=organization.pk)
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    writer = require_work_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    if is_new_repair_order(order):
        raise ValidationError("Для этого ремонта используется новая система работ.")
    if order.work_policy_version != 2:
        raise ValidationError("Для этого ремонта действует прежний порядок ведения работ.")
    return writer, order


def _editable(order):
    if order.status in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        raise ValidationError("Работы выданного или отменённого ремонта изменять нельзя.")


def _replay(*, organization, key, digest):
    previous = RepairTaskEvent.objects.filter(organization=organization, operation_key=key).first()
    if previous is None:
        return None
    if previous.request_digest != digest:
        raise TaskOperationConflict("Ключ операции уже использован с другими данными.")
    return json.loads(previous.new_value)


def _record(*, organization, order, task, user, action, key, digest, before, after):
    RepairTaskEvent.objects.create(
        organization=organization, order=order, task=task, action=action,
        author=user, operation_key=key, request_digest=digest,
        old_value=json.dumps(before, ensure_ascii=False, sort_keys=True),
        new_value=json.dumps(after, ensure_ascii=False, sort_keys=True), revision=task.revision,
    )


def _executor(organization, employee_id):
    if employee_id in (None, ""):
        return None
    try:
        employee_id = int(employee_id)
    except (TypeError, ValueError):
        raise ValidationError("Некорректный исполнитель.")
    member = OrganizationMember.objects.filter(
        organization=organization, employee_id=employee_id,
        role=OrganizationMember.Role.MASTER, status=OrganizationMember.Status.APPROVED,
        user__is_active=True, employee__is_active=True,
        employee__organization=organization, 
    ).filter(Q(employee__user__isnull=True) | Q(employee__user_id=F("user_id"))).first()
    if member is None:
        raise ValidationError("Исполнитель должен быть действующим мастером организации.")
    return Employee.objects.get(pk=employee_id)


def _master_executor_limit(writer, executor):
    if writer.role == OrganizationMember.Role.MASTER and executor is not None and executor.pk != writer.employee_id:
        raise PermissionDenied("Мастер может назначить на задачу только себя.")


@transaction.atomic
def task_rows(*, organization, user, member, order_id):
    _, order = _context(organization=organization, user=user, member=member, order_id=order_id)
    return list(RepairTask.objects.filter(organization=organization, order=order).order_by("created_at", "pk"))


@transaction.atomic
def create_task(*, organization, user, member, order_id, title, plan_description="",
                executor_id=None, is_required=True, price_item_id=None, operation_key):
    writer, order = _context(organization=organization, user=user, member=member, order_id=order_id)
    title = (title or "").strip()
    plan_description = (plan_description or "").strip()
    if not title or len(title) > 180 or len(plan_description) > 2000 or type(is_required) is not bool:
        raise ValidationError("Проверьте название, описание и обязательность работы.")
    executor = _executor(organization, executor_id)
    _master_executor_limit(writer, executor)
    if price_item_id in (None, ""):
        price_item_id = None
    else:
        try:
            price_item_id = int(price_item_id)
        except (TypeError, ValueError):
            raise ValidationError("Некорректная ценовая позиция.")
    if price_item_id is not None and not is_required:
        raise ValidationError("Необязательная работа пока может быть только бесплатной.")
    payload = [title, plan_description, executor.pk if executor else None, is_required, price_item_id]
    key = _key(operation_key)
    digest = _digest(organization=organization, order_id=order_id, user=user, action="create",
                     task_id=None, revision=None, payload=payload)
    previous = _replay(organization=organization, key=key, digest=digest)
    if previous is not None:
        return previous, False
    _editable(order)
    if order.status == CRMOrder.Status.READY:
        raise ValidationError("После перехода в готовность новые задачи не создаются.")
    if price_item_id is not None and (order.final_price is not None or order.paid_amount or CRMCustomerPayment.objects.filter(order=order).exists()):
        raise ValidationError("После подтверждения итоговой цены или оплаты нельзя привязать новую платную работу.")
    price_item = None
    if price_item_id is not None:
        price_item = CRMWorkItem.objects.filter(pk=price_item_id, order=order).first()
        if price_item is None or RepairTask.objects.filter(price_item=price_item).exists():
            raise ValidationError("Ценовая позиция не относится к ремонту или уже связана с задачей.")
    task = RepairTask(
        organization=organization, order=order, title=title, plan_description=plan_description,
        executor=executor, is_required=is_required, price_item=price_item, created_by=user,
    )
    task.full_clean()
    task.save()
    after = _snapshot(task)
    _record(organization=organization, order=order, task=task, user=user, action="create",
            key=key, digest=digest, before={}, after=after)
    return after, True


@transaction.atomic
def apply_task_action(*, organization, user, member, order_id, task_id, action,
                      expected_revision, operation_key, executor_id=None, description=None, part_usage_id=None,
                      result_kind=None):
    writer, order = _context(organization=organization, user=user, member=member, order_id=order_id)
    if action not in {"assign", "start", "complete", "cancel", "result", "link_part"}:
        raise ValidationError("Неизвестное действие с работой.")
    try:
        revision = int(expected_revision)
        if revision < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError("Укажите актуальную ревизию работы.")
    task = RepairTask.objects.select_for_update().filter(
        pk=task_id, organization=organization, order=order,
    ).first()
    if task is None:
        raise Http404
    executor = _executor(organization, executor_id) if action == "assign" else None
    if action == "assign":
        _master_executor_limit(writer, executor)
    normalized_description = (description or "").strip() if action == "result" else None
    if action == "result" and (not normalized_description or len(normalized_description) > 2000):
        raise ValidationError("Результат должен содержать от 1 до 2000 символов.")
    if action == "link_part":
        try:
            part_usage_id = int(part_usage_id)
        except (TypeError, ValueError):
            raise ValidationError("Некорректная установленная деталь.")
    else:
        part_usage_id = None
    if action == "complete":
        result_kind = result_kind or RepairTask.ResultKind.WORK_DONE
        if result_kind not in RepairTask.ResultKind.values:
            raise ValidationError("Некорректный результат завершения работы.")
    elif result_kind is not None:
        raise ValidationError("Результат завершения допустим только для завершения работы.")
    payload = [executor.pk if executor else None, normalized_description, part_usage_id, result_kind]
    key = _key(operation_key)
    digest = _digest(organization=organization, order_id=order_id, user=user, action=action,
                     task_id=task.pk, revision=revision, payload=payload)
    previous = _replay(organization=organization, key=key, digest=digest)
    if previous is not None:
        return previous, False
    _editable(order)
    if task.revision != revision:
        raise TaskOperationConflict("Работа изменена другим пользователем. Обновите данные.")
    before = _snapshot(task)
    result_log = None
    part_link = None
    if action == "assign":
        if task.state in (RepairTask.State.DONE, RepairTask.State.CANCELED):
            raise ValidationError("Исполнителя завершённой или отменённой работы менять нельзя.")
        task.executor = executor
    elif action == "start":
        if task.state != RepairTask.State.PLANNED:
            raise ValidationError("Начать можно только запланированную работу.")
        task.state = RepairTask.State.IN_PROGRESS
        task.started_at = timezone.now()
    elif action == "complete":
        if task.state != RepairTask.State.IN_PROGRESS:
            raise ValidationError("Завершить можно только выполняемую работу.")
        if not task.results.exists():
            raise ValidationError("Перед завершением зафиксируйте результат работы.")
        task.state = RepairTask.State.DONE
        task.completed_at = timezone.now()
        task.result_kind = result_kind
    elif action == "cancel":
        if task.state not in (RepairTask.State.PLANNED, RepairTask.State.IN_PROGRESS):
            raise ValidationError("Эту работу отменить нельзя.")
        if task.price_item_id:
            raise ValidationError("Платную работу можно отменить только вместе с её ценовой позицией; этот сценарий пока недоступен.")
        if task.is_required and (order.final_price is not None or order.paid_amount or CRMCustomerPayment.objects.filter(order=order).exists()):
            raise ValidationError("Обязательную работу после подтверждения цены или оплаты отменить нельзя.")
        task.state = RepairTask.State.CANCELED
    elif action == "result":
        if task.state == RepairTask.State.CANCELED:
            raise ValidationError("Для отменённой работы результат добавлять нельзя.")
        result_log, _ = add_repair_work_log(
            organization=organization, user=user, member=member, order_id=order_id,
            task_id=task.pk, description=normalized_description, operation_key=key,
        )
    elif action == "link_part":
        if task.state == RepairTask.State.CANCELED:
            raise ValidationError("К отменённой работе деталь привязать нельзя.")
        usage = CRMOrderPartUsage.objects.filter(
            pk=part_usage_id, order=order, status=CRMOrderPartUsage.Status.INSTALLED,
            part_item__receipt__organization=organization,
        ).first()
        if usage is None:
            raise ValidationError("Установленная деталь не относится к ремонту.")
        if RepairTaskPartLink.objects.filter(task=task, part_usage=usage).exists():
            raise ValidationError("Деталь уже связана с этой работой.")
        part_link = RepairTaskPartLink.objects.create(task=task, part_usage=usage, created_by=user)
    task.revision += 1
    task.full_clean()
    task.save(update_fields=["executor", "state", "started_at", "completed_at", "result_kind", "revision", "updated_at"])
    after = _snapshot(task)
    if result_log:
        after["result_log_id"] = result_log.pk
    if part_link:
        after["part_link_id"] = part_link.pk
    _record(organization=organization, order=order, task=task, user=user, action=action,
            key=key, digest=digest, before=before, after=after)
    return after, True
