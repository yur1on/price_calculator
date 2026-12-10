"""Tenant-only operational issue after full, reconciled customer payment."""

from decimal import Decimal
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.http import Http404
from django.utils import timezone

from crm.models import CRMCustomerPayment, CRMEvent, CRMOrder
from finance.models import RepairFinance

from .lifecycle_services import require_lifecycle_writer
from .manual_part_costs import manual_part_total, manual_parts_for_order, validate_manual_part_total
from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .order_services import orders_for_organization
from .repair_status_services import locked_workflow_transition
from .services import set_financial_permission


ISSUE_CODE = FinancialPermissionGrant.Code.ISSUE_REPAIR
TOKEN_SALT = "tenant-issue-repair-v1"


class IssueConflict(ValidationError):
    pass


def make_issue_operation_key(*, organization, order_id):
    return signing.dumps(
        {"organization": organization.pk, "order": order_id, "key": str(uuid4())},
        salt=TOKEN_SALT,
    )


def _verified_key(value, organization, order_id):
    if not isinstance(value, str) or len(value) > 512:
        raise ValidationError("Форма выдачи устарела. Обновите карточку.")
    try:
        payload = signing.loads(value, salt=TOKEN_SALT)
        if payload.get("organization") != organization.pk or payload.get("order") != order_id:
            raise ValueError
        return UUID(payload["key"])
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма выдачи устарела. Обновите карточку.")


def require_issue_permission(*, organization, user, member, lock=False):
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False) or member is None:
        raise PermissionDenied
    current = require_lifecycle_writer(
        organization=organization, user=user, member=member, lock=lock,
    )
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
    if not grants.filter(member=current, code=ISSUE_CODE, is_active=True).exists():
        raise PermissionDenied
    return current


def _ledger_total(organization, order_id):
    return CRMCustomerPayment.objects.filter(
        organization=organization, order_id=order_id,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")


def _issue_description(reason):
    return "Ремонт выдан клиенту." + (f" Причина бесплатной выдачи: {reason}" if reason else "")


def _performer(organization, employee_id, *, lock=False):
    if not employee_id:
        return None
    members = OrganizationMember.objects
    if lock:
        members = members.select_for_update(of=("self",))
    current = members.filter(
        organization=organization, employee_id=employee_id,
        status=OrganizationMember.Status.APPROVED, user__is_active=True,
        employee__organization=organization, employee__is_active=True,
        
        role__in=(OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER),
    ).filter(Q(employee__user__isnull=True) | Q(employee__user_id=F("user_id"))).select_related("employee").first()
    if current is None or current.employee.is_owner != (current.role == OrganizationMember.Role.OWNER):
        return None
    return current


def issue_readiness(*, organization, user, member, order_id):
    require_issue_permission(organization=organization, user=user, member=member)
    if not orders_for_organization(organization).filter(pk=order_id).exists():
        raise Http404
    order = CRMOrder.objects.only(
        "id", "status", "employee_id", "finance_repair_id", "agreed_price", "final_price", "paid_amount",
    ).get(pk=order_id, organization=organization)
    due = order.amount_due
    paid = order.paid_amount
    ledger = _ledger_total(organization, order_id)
    reconciled = paid == ledger
    finance_reconciled = order.finance_repair_id is None or RepairFinance.objects.filter(
        pk=order.finance_repair_id, organization=organization,
        employee_id=order.employee_id, revenue=due,
    ).exists()
    return {
        "due": due, "paid": paid, "remaining": max(Decimal("0.00"), due - paid),
        "reconciled": reconciled,
        "finance_reconciled": finance_reconciled,
        "performer_assigned": _performer(organization, order.employee_id) is not None,
        "final_confirmed": order.final_price is not None,
        "issue_description": CRMEvent.objects.filter(
            order=order, event_type=CRMEvent.Type.ISSUE,
        ).values_list("description", flat=True).first() if order.status == CRMOrder.Status.ISSUED else "",
        "can_issue": order.status == CRMOrder.Status.READY and order.final_price is not None and _performer(organization, order.employee_id) is not None and reconciled and finance_reconciled
        and due >= 0 and paid >= 0 and ledger == due,
    }


@transaction.atomic
def issue_tenant_order(*, organization, user, member, order_id, free_reason, operation_key, confirmed):
    require_issue_permission(organization=organization, user=user, member=member, lock=True)
    if not orders_for_organization(organization).filter(pk=order_id).exists():
        raise Http404
    order = CRMOrder.objects.select_for_update().get(pk=order_id, organization=organization)
    key = _verified_key(operation_key, organization, order_id)
    reason = (free_reason or "").strip()
    if confirmed is not True:
        raise ValidationError("Подтвердите выдачу ремонта клиенту.")
    if len(reason) > 255:
        raise ValidationError("Причина бесплатной выдачи слишком длинная.")

    previous = CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.ISSUE, operation_key=key,
    ).first()
    if previous is not None:
        if order.status != CRMOrder.Status.ISSUED or previous.description != _issue_description(reason):
            raise IssueConflict("Этот запрос уже использован с другими данными. Обновите карточку.")
        return order, False

    if order.status != CRMOrder.Status.READY:
        raise ValidationError("Выдача доступна только для ремонта «Готово к выдаче».")
    # READY now records an explicit completion. Issuing still requires a
    # confirmed final price, reconciled ledger and full payment below.
    if order.final_price is None:
        raise ValidationError("Перед выдачей подтвердите итоговую стоимость ремонта.")
    performer = _performer(organization, order.employee_id, lock=True)
    if performer is None:
        raise ValidationError("Перед выдачей назначьте исполнителя ремонта")
    due = order.amount_due
    ledger = _ledger_total(organization, order_id)
    if order.paid_amount != ledger:
        raise IssueConflict("Сумма оплаты не совпадает с журналом. Требуется отдельная сверка.")
    if due < 0 or ledger < 0 or ledger > due:
        raise ValidationError("Стоимость или сумма оплаты некорректна; выдача заблокирована.")
    if ledger < due:
        raise ValidationError("Ремонт нельзя выдать до полной оплаты.")
    if due == 0 and not reason:
        raise ValidationError("Укажите причину бесплатной выдачи.")
    if due > 0 and reason:
        raise ValidationError("Причина бесплатной выдачи допустима только при нулевой стоимости.")

    source, target = locked_workflow_transition(
        organization=organization, order=order, target_system=CRMOrder.Status.ISSUED,
    )
    now = timezone.now()
    fields = {
        "status": CRMOrder.Status.ISSUED,
        "workflow_status_id": target.pk,
        "workflow_revision": order.workflow_revision + 1,
        "issued_at": now,
        "updated_at": now,
    }
    manual_cost = manual_part_total(manual_parts_for_order(order.pk, organization))
    if order.finance_repair_id is None:
        validate_manual_part_total(manual_cost)
        repair = RepairFinance.objects.create(
            organization=organization, date=timezone.localdate(now),
            description=f"{order.number} · {order.device.display_name}",
            revenue=due, part_cost=manual_cost, manual_part_cost=manual_cost,
            employee=performer.employee,
            master_percent=performer.employee.default_percent,
            comment=f"Создано при выдаче CRM-заказа {order.number}.",
        )
        fields["finance_repair_id"] = repair.pk
    else:
        existing = RepairFinance.objects.select_for_update().filter(
            pk=order.finance_repair_id, organization=organization,
            employee_id=performer.employee_id,
        ).first()
        if existing is None or existing.revenue != due:
            raise IssueConflict("Финансовая запись ремонта требует отдельной сверки.")
        if manual_cost:
            if existing.payroll_snapshots.exists():
                raise IssueConflict("Ремонт уже включён в закрытый расчёт зарплаты.")
            validate_manual_part_total(existing.part_cost + manual_cost)
            existing.manual_part_cost += manual_cost
            existing.save(update_fields=["manual_part_cost"])
            existing.recalculate_part_cost()
    # Match the existing explicit warranty-start rule, without changing duration.
    if order.warranty_days and not order.warranty_started_at:
        fields["warranty_started_at"] = now
    # Avoid CRMOrder.save() and legacy finance/referral/Telegram receivers.
    CRMOrder.objects.filter(pk=order.pk, organization=organization).update(**fields)
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.ISSUE,
        description=_issue_description(reason),
        old_value=CRMOrder.Status.READY.label,
        new_value=CRMOrder.Status.ISSUED.label,
        operation_key=key,
        workflow_from_status=source, workflow_to_status=target,
        workflow_from_system=source.system_state, workflow_to_system=target.system_state,
        workflow_from_name=source.name, workflow_to_name=target.name,
        workflow_from_revision=order.workflow_revision,
    )
    for field, value in fields.items():
        setattr(order, field, value)
    return order, True


@transaction.atomic
def set_issue_grant(*, organization, actor, member, active):
    current = OrganizationMember.objects.select_for_update().filter(
        pk=member.pk, organization=organization,
        status=OrganizationMember.Status.APPROVED,
        role=OrganizationMember.Role.ADMIN, user__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    return set_financial_permission(
        organization=organization, actor=actor, member=current,
        code=ISSUE_CODE, active=active,
    )
