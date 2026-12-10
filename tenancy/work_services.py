"""Tenant-only service catalog and work snapshots; no finance or payroll hooks."""

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from uuid import UUID, uuid4

from django.core import signing
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.http import Http404

from crm.models import CRMCustomerPayment, CRMEvent, CRMWorkItem, CRMWorkTemplate

from .lifecycle_services import _locked_order, require_lifecycle_writer
from .models import FinancialPermissionGrant, OrganizationMember, RepairTask, RepairWorkLog
from .price_services import price_block_reason
from .services import has_financial_permission, set_financial_permission


CATALOG_CODE = FinancialPermissionGrant.Code.MANAGE_SERVICE_CATALOG
TOKEN_SALT = "tenant-work-add-v1"
ACTION_TOKEN_SALT = "tenant-work-action-v1"


class WorkCreationConflict(ValidationError):
    """A work creation token was reused with different checked values."""


def is_new_repair_order(order):
    from .work_policy_services import new_repair_schema_available
    if not new_repair_schema_available():
        return False
    from .models import ExperimentalRepairWorkspace
    return ExperimentalRepairWorkspace.objects.filter(organization_id=order.organization_id, order=order).exists()


def require_new_repair_completion(order):
    if not is_new_repair_order(order):
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('tehsfera.repair_completion', true)")
        allowed = cursor.fetchone()[0] == 'allow'
    if not allowed:
        raise ValidationError("Для этого ремонта используйте единое завершение новой системы.")


def work_block_reason(order):
    """The shared pre-financialization gate for all tenant work writes."""
    if is_new_repair_order(order):
        return "Работы этого ремонта изменяются только через новую систему."
    financial_block = price_block_reason(order)
    if financial_block:
        return financial_block + " Корректировка требует отдельного оформления."
    if CRMCustomerPayment.objects.filter(order=order).exists():
        return "Работы нельзя изменять после появления оплаты по заказу. Корректировка требует отдельного оформления."
    if order.work_policy_version == 2:
        # Draft priced lines remain distinct from the last approved snapshot.
        # READY and payments still require an up-to-date work agreement.
        return ""
    if order.agreed_price != Decimal("0.00") or CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.PRICE,
    ).exists():
        return "Работы нельзя изменять после согласования стоимости ремонта. Для пересмотра требуется отдельное оформление с клиентом."
    return ""


def make_work_action_token(*, organization, order_id, work, action):
    if action not in ("update", "delete") or work.order_id != order_id:
        raise ValueError("Недопустимое действие с работой.")
    return signing.dumps({
        "organization": organization.pk, "order": order_id, "work": work.pk,
        "action": action, "version": work.updated_at.isoformat(), "key": str(uuid4()),
    }, salt=ACTION_TOKEN_SALT)


def _verified_action_token(*, token, organization, order_id, work_id, action):
    try:
        payload = signing.loads(token, salt=ACTION_TOKEN_SALT, max_age=7200)
        if not isinstance(payload, dict) or any((
            payload.get("organization") != organization.pk,
            payload.get("order") != order_id,
            payload.get("work") != work_id,
            payload.get("action") != action,
        )):
            raise ValueError
        return UUID(payload["key"]), payload["version"]
    except (signing.BadSignature, TypeError, KeyError, ValueError, AttributeError):
        raise ValidationError("Форма работы устарела или относится к другому заказу. Обновите карточку.")


def require_catalog_manager(*, organization, user, member, lock=False):
    current = require_lifecycle_writer(organization=organization, user=user, member=member, lock=lock)
    if current.role == OrganizationMember.Role.OWNER:
        return current
    if current.role != OrganizationMember.Role.ADMIN or not has_financial_permission(member=current, code=CATALOG_CODE):
        raise PermissionDenied("Нет разрешения на управление каталогом услуг")
    return current


def require_work_writer(*, organization, user, member, lock=False):
    current = require_lifecycle_writer(organization=organization, user=user, member=member, lock=lock)
    if current.role == OrganizationMember.Role.ADMIN and not has_financial_permission(member=current, code=CATALOG_CODE):
        raise PermissionDenied("Нет разрешения на добавление работ")
    return current


def catalog_for_organization(*, organization, user, member):
    require_catalog_manager(organization=organization, user=user, member=member)
    return CRMWorkTemplate.objects.filter(organization=organization).order_by("sort_order", "name", "pk")


@transaction.atomic
def save_catalog_service(*, organization, user, member, name, default_price, description="", is_active=True, sort_order=0, pk=None):
    require_catalog_manager(organization=organization, user=user, member=member, lock=True)
    if pk is None:
        service = CRMWorkTemplate(organization=organization)
    else:
        service = CRMWorkTemplate.objects.select_for_update().filter(organization=organization, pk=pk).first()
        if service is None:
            raise Http404
    service.name = (name or "").strip()
    service.default_price = default_price
    service.description = description or ""
    service.is_active = bool(is_active)
    service.sort_order = sort_order
    service.full_clean()
    service.save()
    return service


@transaction.atomic
def set_catalog_grant(*, organization, actor, member, active):
    # The existing grant and audit tables remain the single permission mechanism.
    current = OrganizationMember.objects.select_for_update().filter(
        pk=member.pk, organization=organization,
        status=OrganizationMember.Status.APPROVED, role=OrganizationMember.Role.ADMIN,
        user__is_active=True,
    ).first()
    if current is None:
        raise PermissionDenied
    return set_financial_permission(
        organization=organization, actor=actor, member=current,
        code=CATALOG_CODE, active=active,
    )


def make_work_submission_token(*, organization, order_id):
    return signing.dumps({"organization": organization.pk, "order": order_id, "nonce": uuid4().hex}, salt=TOKEN_SALT)


def _validate_token(*, token, organization, order_id):
    try:
        payload = signing.loads(token, salt=TOKEN_SALT, max_age=7200)
    except (signing.BadSignature, TypeError):
        raise ValidationError("Форма устарела. Обновите страницу и повторите действие.")
    if not isinstance(payload, dict) or payload.get("organization") != organization.pk or payload.get("order") != order_id:
        raise ValidationError("Форма принадлежит другому ремонту или мастерской.")
    return "work-request:" + sha256(token.encode()).hexdigest()


@transaction.atomic
def add_catalog_work(*, organization, user, member, order_id, template_id=None, quantity, token,
                     name=None, unit_price=None, comment=""):
    writer = require_work_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    marker = _validate_token(token=token, organization=organization, order_id=order_id)
    template = None
    if template_id is not None:
        template = CRMWorkTemplate.objects.filter(
            pk=template_id, organization=organization, is_active=True,
        ).first()
        if template is None:
            raise Http404
    try:
        amount = Decimal(str(quantity))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Укажите допустимое количество.")
    work = CRMWorkItem(
        order=order, name=(name or (template.name if template else "")).strip(),
        quantity=amount, unit_price=unit_price if unit_price is not None else (
            template.default_price if template else None
        ), comment=(comment or "").strip(),
    )
    work.full_clean()
    request_hash = sha256(json.dumps([
        organization.pk, order.pk, user.pk, template.pk if template else None,
        work.name, str(work.quantity.quantize(Decimal("0.01"))),
        str(work.unit_price.quantize(Decimal("0.01"))), work.comment,
    ], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    previous = CRMEvent.objects.filter(
        order=order, event_type=CRMEvent.Type.WORK, old_value=marker,
    ).first()
    if previous is not None:
        if previous.workflow_request_hash and previous.workflow_request_hash != request_hash:
            raise WorkCreationConflict("Ключ создания работы уже использован с другими данными.")
        saved = CRMWorkItem.objects.filter(order=order, pk=previous.new_value).first()
        if saved is None:
            raise ValidationError("Запись работы не найдена; повторите действие после проверки истории.")
        return saved, False
    blocked = work_block_reason(order)
    if blocked:
        raise ValidationError(blocked)
    work.save()
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.WORK,
        description=f"Добавлена работа «{work.name}».",
        old_value=marker, new_value=str(work.pk), workflow_request_hash=request_hash,
    )
    return work, True


@transaction.atomic
def update_catalog_work(*, organization, user, member, order_id, work_id, name, quantity, unit_price,
                        comment="", token):
    writer = require_work_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    key, version = _verified_action_token(
        token=token, organization=organization, order_id=order_id, work_id=work_id, action="update",
    )
    try:
        digest = sha256(json.dumps([organization.pk, order.pk, user.pk, work_id, (name or "").strip(),
                                    str(Decimal(str(quantity)).quantize(Decimal("0.01"))),
                                    str(Decimal(str(unit_price)).quantize(Decimal("0.01"))), (comment or "").strip()],
                                   ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Укажите допустимые количество и цену.")
    previous = CRMEvent.objects.filter(order=order, event_type=CRMEvent.Type.WORK, operation_key=key).first()
    if previous is not None:
        if previous.workflow_request_hash and previous.workflow_request_hash != digest:
            raise WorkCreationConflict("Этот запрос изменения уже использован с другими данными.")
        return None, False
    blocked = work_block_reason(order)
    if blocked:
        raise ValidationError(blocked)
    work = CRMWorkItem.objects.select_for_update().filter(pk=work_id, order=order).first()
    if work is None:
        raise Http404
    if work.updated_at.isoformat() != version:
        raise ValidationError("Работа уже изменена. Обновите карточку и повторите действие.")
    old = f"{work.name}: {work.quantity} × {work.unit_price}"
    work.name = (name or "").strip()
    work.quantity = quantity
    work.unit_price = unit_price
    work.comment = (comment or "").strip()
    work.full_clean()
    work.save()
    new = f"{work.name}: {work.quantity} × {work.unit_price}"
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.WORK,
        description=f"Работа «{work.name}» изменена.", old_value=old, new_value=new, operation_key=key,
        workflow_request_hash=digest,
    )
    return work, True


@transaction.atomic
def delete_catalog_work(*, organization, user, member, order_id, work_id, token):
    writer = require_work_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    key, version = _verified_action_token(
        token=token, organization=organization, order_id=order_id, work_id=work_id, action="delete",
    )
    if CRMEvent.objects.filter(order=order, event_type=CRMEvent.Type.WORK, operation_key=key).exists():
        return False
    blocked = work_block_reason(order)
    if blocked:
        raise ValidationError(blocked)
    work = CRMWorkItem.objects.select_for_update().filter(pk=work_id, order=order).first()
    if work is None:
        raise Http404
    if work.updated_at.isoformat() != version:
        raise ValidationError("Работа уже изменена. Обновите карточку и повторите действие.")
    old = f"{work.name}: {work.quantity} × {work.unit_price}"
    name = work.name
    if order.work_policy_version == 2 and RepairTask.objects.filter(price_item=work).exists():
        raise ValidationError("Ценовая позиция связана с задачей. Удаление требует отдельного изменения состава работ.")
    if RepairWorkLog.objects.filter(organization=organization, order=order, price_item=work).exists():
        raise ValidationError("Ценовая позиция связана с фактическим результатом ремонта и не может быть удалена.")
    work.delete()
    CRMEvent.objects.create(
        order=order, author=user, event_type=CRMEvent.Type.WORK,
        description=f"Удалена работа «{name}».", old_value=old, new_value="", operation_key=key,
    )
    return True
