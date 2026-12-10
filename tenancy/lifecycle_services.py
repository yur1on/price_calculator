"""Tenant-scoped repair lifecycle without legacy finance or notification hooks."""

import hashlib
import json
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from crm.models import CRMComment, CRMCustomerPayment, CRMEvent, CRMOrder, CRMOrderPartUsage

from .models import OrganizationMember
from .order_services import order_visible_to_member, orders_for_organization
from .repair_status_services import locked_workflow_transition
from .staff_services import approved_master


def require_lifecycle_writer(*, organization, user, member, lock=False):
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
        return approved_master(organization, user, current, lock=lock)
    if current.role not in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN):
        raise PermissionDenied
    return current


def _locked_order(organization, pk, writer, *, allow_unassigned_master=False):
    order = CRMOrder.objects.select_for_update().filter(pk=pk, organization=organization).first()
    if order is None or not orders_for_organization(organization).filter(pk=pk).exists():
        raise Http404
    if writer.role == OrganizationMember.Role.MASTER and not allow_unassigned_master and order.employee_id != writer.employee_id:
        raise Http404
    return order


def _transition_hash(*, organization, order_id, user_id, revision, source_id, source_system,
                     target_id, target_system, explicit_target, completion_result="",
                     completion_reason="", completion_confirmed=False, cancel_reason=""):
    data = [organization.pk, order_id, user_id, revision, str(source_id), source_system,
            str(target_id), target_system, explicit_target]
    if completion_result or completion_reason or completion_confirmed or cancel_reason:
        data.extend((completion_result, completion_reason, completion_confirmed, cancel_reason))
    return hashlib.sha256(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def completion_warnings(order):
    """Advisory work and agreement state; READY itself is an explicit completion."""
    from .work_services import is_new_repair_order
    if order.work_policy_version != 2 or is_new_repair_order(order):
        return [], []
    from .models import RepairTask
    unfinished = list(RepairTask.objects.filter(
        organization_id=order.organization_id, order=order, is_required=True,
        state__in=(RepairTask.State.PLANNED, RepairTask.State.IN_PROGRESS),
    ).order_by("pk").values_list("title", flat=True))
    warnings = []
    if unfinished:
        warnings.append("Есть незавершённые обязательные задачи: " + ", ".join(unfinished[:8]))
    if order.work_items.exists() or order.repair_tasks.exists():
        from .repair_work_agreement_services import require_current_approval
        if order.paid_amount or CRMCustomerPayment.objects.filter(order=order).exists() or order.work_agreements.exists():
            try:
                require_current_approval(order)
            except ValidationError:
                warnings.append("Состав или стоимость ещё не согласованы. Итоговую цену и выдачу потребуется оформить отдельно.")
    return unfinished, warnings


def saved_completion_readiness(order):
    """Describe saved completion evidence; the transition rechecks under its order lock."""
    from .models import RepairTask, RepairWorkAgreement, RepairWorkLog
    logs = RepairWorkLog.objects.filter(organization_id=order.organization_id, order=order)
    from .work_services import is_new_repair_order
    new_repair = is_new_repair_order(order)
    if order.work_policy_version == 2 and not new_repair:
        logs = logs.filter(Q(task__isnull=True) | Q(task__state=RepairTask.State.DONE))
        task = order.repair_tasks.filter(state=RepairTask.State.DONE).order_by("pk").first()
        evidence = logs.order_by("pk").values_list("description", flat=True).first() or (task.title if task else "")
    else:
        evidence = logs.order_by("pk").values_list("description", flat=True).first() or order.work_items.order_by("pk").values_list("name", flat=True).first() or ""
    unfinished, _ = completion_warnings(order)
    reason = ""
    if order.work_policy_version == 2 and not new_repair:
        from .repair_work_agreement_services import require_current_approval
        existing_agreement = RepairWorkAgreement.objects.filter(organization_id=order.organization_id, order=order).exists()
        payment_exists = bool(order.paid_amount) or CRMCustomerPayment.objects.filter(
            organization_id=order.organization_id, order=order,
        ).exists()
        if existing_agreement or payment_exists:
            try:
                require_current_approval(order)
            except ValidationError as exc:
                reason = exc.messages[0]
    return {"has_work": bool(evidence), "has_final_price": order.final_price is not None,
            "unfinished_tasks": unfinished, "blocked_reason": reason,
            "can_direct": bool(evidence and order.final_price is not None and not unfinished and not reason),
            "result": evidence[:200]}


@transaction.atomic
def change_tenant_status(*, organization, user, member, pk, new_status,
                         workflow_status_id=None, workflow_revision=None, operation_key=None,
                         completion_result="", completion_reason="", completion_confirmed=False,
                         cancel_reason="", require_saved=False):
    writer = require_lifecycle_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, pk, writer)
    if new_status not in CRMOrder.Status.values:
        raise ValidationError("Неизвестный статус ремонта.")
    explicit_target = workflow_status_id is not None
    result = (completion_result or "").strip()
    reason = (completion_reason or "").strip()
    cancel = (cancel_reason or "").strip()
    confirmed = completion_confirmed is True or completion_confirmed == "1"
    if len(result) > 200 or len(reason) > 200 or len(cancel) > 300:
        raise ValidationError("Результат или причина слишком длинные.")
    try:
        target_id = UUID(str(workflow_status_id)) if explicit_target else None
        key = UUID(str(operation_key)) if operation_key else uuid4()
        revision = int(workflow_revision) if workflow_revision is not None else order.workflow_revision
        if revision < 0 or (operation_key and workflow_revision is None):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("Ключ операции или ревизия статуса некорректны.")
    if operation_key:
        previous = CRMEvent.objects.filter(
            order=order, event_type=CRMEvent.Type.STATUS, operation_key=key,
        ).first()
        if previous is not None:
            stored_hash = _transition_hash(
                organization=organization, order_id=pk, user_id=user.pk,
                revision=revision, source_id=previous.workflow_from_status_id,
                source_system=previous.workflow_from_system,
                target_id=target_id if explicit_target else previous.workflow_to_status_id,
                target_system=new_status, explicit_target=explicit_target,
                completion_result=result, completion_reason=reason,
                completion_confirmed=confirmed, cancel_reason=cancel,
            )
            if previous.workflow_request_hash != stored_hash or (
                explicit_target and previous.workflow_to_status_id != target_id
            ):
                raise ValidationError("Этот ключ перехода уже использован с другими данными.")
            return order, True
    if workflow_revision is not None and revision != order.workflow_revision:
        raise ValidationError("Статус заказа изменился. Обновите карточку.")
    if new_status == CRMOrder.Status.ISSUED:
        raise ValidationError("Выдача недоступна до tenant-aware финальной проверки.")
    if new_status != order.status and new_status not in order.allowed_next_statuses:
        raise ValidationError("Этот переход статуса недоступен.")
    source, target = locked_workflow_transition(
        organization=organization, order=order, target_id=target_id,
        target_system=new_status,
    )
    if source.pk == target.pk:
        return order, False
    if new_status == order.status and not explicit_target:
        return order, False
    description = "Статус заказа изменён."
    if new_status == CRMOrder.Status.READY:
        from .work_services import require_new_repair_completion
        require_new_repair_completion(order)
        readiness = saved_completion_readiness(order)
        if require_saved or (not confirmed and not result):
            if readiness["blocked_reason"]:
                raise ValidationError(readiness["blocked_reason"])
            if not readiness["has_work"]:
                raise ValidationError("Сначала сохраните выполненную работу или результат диагностики.")
            if not readiness["has_final_price"]:
                raise ValidationError("Сначала подтвердите итоговую стоимость ремонта.")
        if not confirmed and not result:
            if not readiness["can_direct"]:
                raise ValidationError("Для завершения необходимы выполненная работа, подтверждённая итоговая стоимость и завершённые обязательные задачи.")
            result = readiness["result"]
            confirmed = True
            # The operation hash must reflect the original request, including on retry.
            direct_completion = True
        else:
            direct_completion = False
        if not confirmed:
            raise ValidationError("Подтвердите завершение ремонта.")
        if not result:
            raise ValidationError("Укажите результат диагностики или ремонта.")
        unfinished, _ = completion_warnings(order)
        if unfinished and not reason:
            raise ValidationError("Укажите причину завершения с незавершёнными обязательными задачами.")
        description = ("Ремонт завершён. По сохранённым работам: " if direct_completion else "Ремонт завершён. Результат: ") + result
        if reason:
            description += ". Причина незавершённых задач: " + reason
    elif new_status == CRMOrder.Status.CANCELED:
        if not cancel:
            raise ValidationError("Укажите причину отказа или отмены.")
        if order.paid_amount or CRMCustomerPayment.objects.filter(organization=organization, order=order).exists():
            raise ValidationError("Ремонт с оплатой нельзя отменить без отдельного оформления возврата.")
        if order.final_price is not None and order.final_price > 0:
            raise ValidationError("Ремонт с подтверждённой итоговой стоимостью нельзя отменить без отдельного оформления обязательств.")
        if order.finance_repair_id or CRMOrderPartUsage.objects.filter(order=order, status=CRMOrderPartUsage.Status.INSTALLED).exists():
            raise ValidationError("Ремонт с финансовой записью или установленной деталью нельзя отменить без отдельной сверки.")
        description = "Отказ или отмена. Причина: " + cancel
    now = timezone.now()
    request_hash = _transition_hash(
        organization=organization, order_id=pk, user_id=user.pk,
        revision=revision, source_id=source.pk, source_system=source.system_state,
        target_id=target.pk, target_system=target.system_state, explicit_target=explicit_target,
        completion_result="" if new_status == CRMOrder.Status.READY and direct_completion else result, completion_reason=reason,
        completion_confirmed=False if new_status == CRMOrder.Status.READY and direct_completion else confirmed, cancel_reason=cancel,
    )
    fields = {"status": new_status, "workflow_status_id": target.pk,
              "workflow_revision": order.workflow_revision + 1, "updated_at": now}
    if new_status == CRMOrder.Status.READY and not order.ready_at:
        fields["ready_at"] = now
    if new_status == CRMOrder.Status.READY and order.status == CRMOrder.Status.DIAGNOSTIC:
        fields["diagnostic_result"] = result
    # QuerySet.update deliberately avoids global CRMOrder post_save receivers.
    CRMOrder.objects.filter(pk=order.pk, organization=organization).update(**fields)
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.STATUS,
        description=description,
        old_value=CRMOrder.Status(order.status).label,
        new_value=CRMOrder.Status(new_status).label,
        operation_key=key,
        workflow_from_status=source, workflow_to_status=target,
        workflow_from_system=source.system_state, workflow_to_system=target.system_state,
        workflow_from_name=source.name, workflow_to_name=target.name,
        workflow_from_revision=order.workflow_revision, workflow_request_hash=request_hash,
    )
    from crm.services import _notify_order_status_safely
    transaction.on_commit(lambda: _notify_order_status_safely(order.pk, new_status))
    order.status = new_status
    for field, value in fields.items():
        setattr(order, field, value)
    return order, True


@transaction.atomic
def add_tenant_comment(*, organization, user, member, pk, text):
    writer = require_lifecycle_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, pk, writer)
    clean_text = (text or "").strip()
    if not clean_text:
        raise ValidationError("Введите комментарий.")
    if len(clean_text) > 10000:
        raise ValidationError("Комментарий слишком длинный.")
    comment = CRMComment.objects.create(order=order, author=user, text=clean_text)
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.COMMENT,
        description="Добавлен комментарий.",
    )
    return comment


def history_for_member(organization, user, member, pk):
    order_visible_to_member(organization, user, member, pk)
    member_user_ids = OrganizationMember.objects.filter(
        organization=organization,
    ).values("user_id")
    return CRMEvent.objects.filter(
        order_id=pk, order__organization=organization,
        event_type__in=(CRMEvent.Type.STATUS, CRMEvent.Type.ISSUE),
    ).filter(Q(author__isnull=True) | Q(author_id__in=member_user_ids)).select_related("author")


def comments_for_member(organization, user, member, pk):
    order_visible_to_member(organization, user, member, pk)
    member_user_ids = OrganizationMember.objects.filter(
        organization=organization,
    ).values("user_id")
    return CRMComment.objects.filter(
        order_id=pk, order__organization=organization,
        author_id__in=member_user_ids,
    ).select_related("author")
