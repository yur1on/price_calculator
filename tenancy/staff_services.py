from django.db.models import F, Q
"""Explicit tenant staff operations; legacy Employee.user remains untouched."""

from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone

from crm.models import CRMEvent, CRMOrder
from finance.models import Employee

from .models import FinancialPermissionGrant, OrganizationMember
from .order_services import orders_for_organization
from .services import has_financial_permission, set_financial_permission


STAFF_PERMISSION_CODES = tuple(FinancialPermissionGrant.Code.values)


def _owner(organization, actor, lock=False):
    qs = OrganizationMember.objects.select_related("organization")
    if lock:
        qs = qs.select_for_update()
    member = qs.filter(
        organization=organization, user=actor, user__is_active=True,
        organization__is_active=True, role=OrganizationMember.Role.OWNER,
        status=OrganizationMember.Status.APPROVED,
    ).first()
    if member is None:
        raise PermissionDenied
    return member


def approved_master(organization, user, member, lock=False):
    qs = OrganizationMember.objects.select_related("employee")
    if lock:
        qs = qs.select_for_update()
    current = qs.filter(
        pk=member.pk, organization=organization, user=user, user__is_active=True,
        organization__is_active=True, status=OrganizationMember.Status.APPROVED,
        role=OrganizationMember.Role.MASTER, employee__is_active=True,
        employee__organization=organization, 
    ).filter(Q(employee__user__isnull=True) | Q(employee__user_id=F("user_id"))).first()
    if current is None:
        raise PermissionDenied
    return current


@transaction.atomic
def set_master_percent(*, organization, actor, member_id, percent):
    """Set the default rate for future tenant repair snapshots only."""
    _owner(organization, actor, lock=True)
    member = OrganizationMember.objects.select_for_update(of=("self",)).select_related("employee").filter(
        pk=member_id, organization=organization, role=OrganizationMember.Role.MASTER,
        status=OrganizationMember.Status.APPROVED, user__is_active=True,
        employee__organization=organization, employee__is_active=True,
        employee__is_owner=False, 
    ).first()
    if member is None:
        raise Http404
    try:
        rate = Decimal(str(percent).replace(",", "."))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Укажите процент от 0 до 100 с двумя знаками после запятой.")
    if not rate.is_finite() or rate < 0 or rate > 100 or rate.as_tuple().exponent < -2:
        raise ValidationError("Укажите процент от 0 до 100 с двумя знаками после запятой.")
    employee = Employee.objects.select_for_update().get(pk=member.employee_id)
    employee.default_percent = rate
    employee.full_clean()
    employee.save(update_fields=["default_percent"])
    return employee


def _employee_for_master(member, name, percent=0, pay_interval_days=None, pay_schedule_start=None):
    employee = member.employee
    if employee is None:
        employee = Employee(organization=member.organization, user=None, is_owner=False)
    employee.name = name
    employee.default_percent = percent
    employee.pay_interval_days = pay_interval_days
    employee.pay_schedule_start = pay_schedule_start if pay_interval_days else None
    employee.is_active = member.status == OrganizationMember.Status.APPROVED
    employee.full_clean()
    employee.save()
    return employee


@transaction.atomic
def create_staff_account(*, organization, actor, data):
    """Create one login and its tenant membership without owner registration."""
    _owner(organization, actor, lock=True)
    username = data["username"].strip()
    users = get_user_model().objects
    if users.select_for_update().filter(username__iexact=username).exists():
        raise ValidationError("Этот логин уже занят. Для существующего аккаунта используйте приглашение.")
    role = data["role"]
    if role not in (OrganizationMember.Role.MASTER, OrganizationMember.Role.ADMIN):
        raise ValidationError("Недопустимая роль сотрудника.")
    try:
        user = users.create_user(
            username=username, password=data["temporary_password"],
            first_name=data["name"].strip(), is_active=True,
            is_staff=False, is_superuser=False,
        )
    except IntegrityError as error:
        raise ValidationError(
            "Этот логин уже занят. Для существующего аккаунта используйте приглашение."
        ) from error
    status = OrganizationMember.Status.APPROVED if data.get("is_active") else OrganizationMember.Status.SUSPENDED
    member = OrganizationMember.objects.create(
        organization=organization, user=user, role=role, status=status,
        must_change_password=True,
    )
    if role == OrganizationMember.Role.MASTER:
        member.employee = _employee_for_master(
            member, user.first_name, data.get("percent") or 0,
            data.get("pay_interval_days", 14), data.get("pay_schedule_start") or timezone.localdate(),
        )
        member.save(update_fields=["employee", "updated_at"])
    return member


@transaction.atomic
def update_staff_account(*, organization, actor, member_id, data):
    _owner(organization, actor, lock=True)
    member = OrganizationMember.objects.select_for_update(of=("self",)).select_related("user", "employee").filter(
        pk=member_id, organization=organization,
        status__in=(OrganizationMember.Status.APPROVED, OrganizationMember.Status.SUSPENDED),
    ).first()
    if member is None:
        raise Http404
    if member.role == OrganizationMember.Role.OWNER or member.user_id == actor.pk:
        raise PermissionDenied
    role = data["role"]
    if role not in (OrganizationMember.Role.MASTER, OrganizationMember.Role.ADMIN):
        raise ValidationError("Недопустимая роль сотрудника.")
    member.user.first_name = data["name"].strip()
    member.user.save(update_fields=["first_name"])
    member.role = role
    member.status = OrganizationMember.Status.APPROVED if data.get("is_active") else OrganizationMember.Status.SUSPENDED
    if role == OrganizationMember.Role.MASTER:
        member.employee = _employee_for_master(
            member, member.user.first_name, data.get("percent") or 0,
            data.get("pay_interval_days", member.employee.pay_interval_days if member.employee_id else 14),
            data.get("pay_schedule_start", member.employee.pay_schedule_start if member.employee_id else timezone.localdate()),
        )
    elif member.employee_id:
        member.employee.name = member.user.first_name
        member.employee.is_active = False
        member.employee.save(update_fields=["name", "is_active"])
    member.save(update_fields=["employee", "role", "status", "updated_at"])
    return member


@transaction.atomic
def set_staff_access(*, organization, actor, member_id, active):
    _owner(organization, actor, lock=True)
    member = OrganizationMember.objects.select_for_update(of=("self",)).select_related("employee").filter(
        pk=member_id, organization=organization,
        status__in=(OrganizationMember.Status.APPROVED, OrganizationMember.Status.SUSPENDED),
    ).first()
    if member is None:
        raise Http404
    if member.role == OrganizationMember.Role.OWNER or member.user_id == actor.pk:
        raise PermissionDenied
    # Revoked invitations from older versions may also be marked suspended.
    if active and member.status != OrganizationMember.Status.APPROVED and not member.had_approved_access:
        raise PermissionDenied
    approved = member.status == OrganizationMember.Status.APPROVED
    member.had_approved_access = member.had_approved_access or approved
    member.status = OrganizationMember.Status.APPROVED if active else OrganizationMember.Status.SUSPENDED
    member.save(update_fields=["status", "had_approved_access", "updated_at"])
    if member.employee_id:
        member.employee.is_active = bool(active and member.role == OrganizationMember.Role.MASTER)
        member.employee.save(update_fields=["is_active"])
    return member


@transaction.atomic
def reset_staff_password(*, organization, actor, member_id, temporary_password):
    _owner(organization, actor, lock=True)
    member = OrganizationMember.objects.select_for_update().select_related("user").filter(
        pk=member_id, organization=organization,
        status__in=(OrganizationMember.Status.APPROVED, OrganizationMember.Status.SUSPENDED),
    ).first()
    if member is None:
        raise Http404
    if member.role == OrganizationMember.Role.OWNER or member.user_id == actor.pk:
        raise PermissionDenied
    member.user.set_password(temporary_password)
    member.user.save(update_fields=["password"])
    member.must_change_password = True
    member.save(update_fields=["must_change_password", "updated_at"])
    return member


@transaction.atomic
def set_staff_permissions(*, organization, actor, member_id, enabled_codes):
    _owner(organization, actor, lock=True)
    member = OrganizationMember.objects.select_for_update().filter(
        pk=member_id, organization=organization,
    ).first()
    if member is None:
        raise Http404
    if member.role != OrganizationMember.Role.ADMIN or member.status != OrganizationMember.Status.APPROVED:
        raise PermissionDenied
    enabled = set(enabled_codes) & set(STAFF_PERMISSION_CODES)
    for code in STAFF_PERMISSION_CODES:
        set_financial_permission(
            organization=organization, actor=actor, member=member,
            code=code, active=code in enabled,
        )
    return member


def staff_permission_rows(member):
    return [
        {
            "code": code, "label": label,
            "active": has_financial_permission(member=member, code=code),
        }
        for code, label in FinancialPermissionGrant.Code.choices
    ]


@transaction.atomic
def invite_existing_user(*, organization, actor, username, role):
    _owner(organization, actor, lock=True)
    if role not in (OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER):
        raise ValidationError("Недопустимая роль приглашения.")
    username = (username or "").strip()
    if not username:
        raise ValidationError("Укажите логин пользователя.")
    target = get_user_model().objects.filter(username=username, is_active=True).first()
    if target is None or target.pk == actor.pk:
        return None  # The UI deliberately gives the same response as for an existing account.
    existing = OrganizationMember.objects.select_for_update().filter(
        organization=organization, user=target,
    ).first()
    if existing is not None:
        return None  # Never revive revoked membership or change an existing role implicitly.
    return OrganizationMember.objects.create(
        organization=organization, user=target, role=role,
        status=OrganizationMember.Status.INVITED,
    )


@transaction.atomic
def accept_invitation(*, user, member_id):
    member = OrganizationMember.objects.select_for_update().select_related("organization").filter(
        pk=member_id, user=user, user__is_active=True, organization__is_active=True,
    ).first()
    if member is None:
        raise Http404
    if member.status == OrganizationMember.Status.APPROVED:
        return member  # Idempotent retry by the intended recipient.
    if member.status != OrganizationMember.Status.INVITED or member.role not in (
        OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER,
    ):
        raise PermissionDenied
    if member.role == OrganizationMember.Role.MASTER:
        employee, _ = Employee.objects.get_or_create(
            organization=member.organization, user=user,
            defaults={"name":(user.get_full_name() or user.get_username())[:120], "default_percent":0},
        )
        member.employee = employee
    member.status = OrganizationMember.Status.APPROVED
    member.had_approved_access = True
    member.save(update_fields=["employee", "status", "had_approved_access", "updated_at"])
    return member


@transaction.atomic
def change_member_role(*, organization, actor, member_id, role):
    _owner(organization, actor, lock=True)
    if role not in (OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER):
        raise ValidationError("Недопустимая роль.")
    member = OrganizationMember.objects.select_for_update(of=("self",)).filter(
        pk=member_id, organization=organization,
    ).first()
    if member is None:
        raise Http404
    if member.role == OrganizationMember.Role.OWNER or member.status != OrganizationMember.Status.APPROVED:
        raise PermissionDenied
    if role == OrganizationMember.Role.MASTER and member.employee_id is None:
        member.employee = Employee.objects.create(
            organization=organization,
            name=(member.user.get_full_name() or member.user.get_username())[:120],
            user=None, default_percent=0,
        )
    if role != member.role:
        # A role transition must not activate grants from an earlier role.
        for code in FinancialPermissionGrant.objects.select_for_update().filter(
            member=member, is_active=True,
        ).values_list("code", flat=True):
            set_financial_permission(
                organization=organization, actor=actor, member=member, code=code, active=False,
            )
    if member.employee_id and member.employee.is_active != (role == OrganizationMember.Role.MASTER):
        member.employee.is_active = role == OrganizationMember.Role.MASTER
        member.employee.save(update_fields=["is_active"])
    member.role = role
    member.save(update_fields=["role", "employee", "updated_at"])
    return member


@transaction.atomic
def revoke_member(*, organization, actor, member_id):
    _owner(organization, actor, lock=True)
    member = OrganizationMember.objects.select_for_update().filter(
        pk=member_id, organization=organization,
    ).first()
    if member is None:
        raise Http404
    if member.role == OrganizationMember.Role.OWNER:
        raise PermissionDenied  # Includes protection of the last active OWNER.
    if member.status == OrganizationMember.Status.APPROVED:
        member.had_approved_access = True
        member.status = OrganizationMember.Status.SUSPENDED
        member.save(update_fields=["status", "had_approved_access", "updated_at"])
        if member.employee_id and member.employee.is_active:
            member.employee.is_active = False
            member.employee.save(update_fields=["is_active"])
    elif member.status != OrganizationMember.Status.SUSPENDED:
        raise PermissionDenied
    return member


@transaction.atomic
def revoke_invitation(*, organization, actor, username):
    _owner(organization, actor, lock=True)
    target = get_user_model().objects.filter(username=(username or "").strip()).first()
    if target is None:
        return None
    member = OrganizationMember.objects.select_for_update().filter(
        organization=organization, user=target,
        status=OrganizationMember.Status.INVITED,
    ).first()
    if member is None:
        return None
    member.status = OrganizationMember.Status.REJECTED
    member.save(update_fields=["status", "updated_at"])
    return member


@transaction.atomic
def assign_master(*, organization, actor, order_id, member_id=None, employee_id=None):
    from crm.services import sync_finance_repair
    from finance.models import PayrollRepairSnapshot, RepairFinance
    from .lifecycle_services import require_lifecycle_writer

    writer = OrganizationMember.objects.filter(organization=organization, user=actor).first()
    if writer is None:
        raise PermissionDenied
    require_lifecycle_writer(organization=organization, user=actor, member=writer, lock=True)
    order = CRMOrder.objects.select_for_update().filter(pk=order_id, organization=organization).first()
    if order is None or not orders_for_organization(organization).filter(pk=order_id).exists():
        raise Http404
    if order.status in (CRMOrder.Status.ISSUED, CRMOrder.Status.CANCELED):
        raise ValidationError("Мастер выданного или отменённого ремонта не изменяется.")
    linked_repair = RepairFinance.objects.select_for_update().filter(
        pk=order.finance_repair_id, organization=organization,
    ).first() if order.finance_repair_id else RepairFinance.objects.select_for_update().filter(
        crm_part_usages__order=order, organization=organization,
    ).first()
    if linked_repair and PayrollRepairSnapshot.objects.filter(repair=linked_repair).exists():
        raise ValidationError("Мастер ремонта с закрытым начислением не изменяется.")
    if member_id not in (None, ""):
        if not str(member_id).isascii() or not str(member_id).isdecimal() or len(str(member_id)) > 18:
            raise ValidationError("Выберите действующего мастера этой мастерской.")
        member = OrganizationMember.objects.select_for_update(of=("self",)).filter(
            pk=member_id, organization=organization,
            role__in=(OrganizationMember.Role.MASTER, OrganizationMember.Role.OWNER),
            status=OrganizationMember.Status.APPROVED, user__is_active=True,
        ).select_related("employee", "user").first()
        if member is not None and member.role == OrganizationMember.Role.OWNER and member.employee_id is None:
            member.employee = Employee.objects.create(
                organization=organization,
                name=(member.user.get_full_name() or member.user.get_username())[:120],
                user=None, is_owner=True, default_percent=0,
            )
            member.save(update_fields=["employee", "updated_at"])
        employee_id = member.employee_id if member else None
    if not str(employee_id).isascii() or not str(employee_id).isdecimal() or len(str(employee_id)) > 18:
        raise ValidationError("Выберите действующего исполнителя этой мастерской.")
    employee = Employee.objects.select_for_update().filter(pk=employee_id, organization=organization, is_active=True).first()
    if employee is None or (employee.user_id and not OrganizationMember.objects.filter(
        organization=organization, user_id=employee.user_id, employee=employee,
        status=OrganizationMember.Status.APPROVED, user__is_active=True,
        role__in=(OrganizationMember.Role.MASTER, OrganizationMember.Role.OWNER),
    ).exists()):
        raise ValidationError("Выберите действующего исполнителя этой мастерской.")
    if order.employee_id == employee.pk:
        return order, False
    old_name = Employee.objects.filter(pk=order.employee_id).values_list("name", flat=True).first() or "Не назначен"
    CRMOrder.objects.filter(pk=order.pk, organization=organization).update(employee=employee, updated_at=timezone.now())
    order.employee = employee
    if linked_repair:
        sync_finance_repair(order)
    CRMEvent.objects.create(
        order=order, author=actor, event_type=CRMEvent.Type.EMPLOYEE,
        description="Мастер назначен.", old_value=old_name, new_value=employee.name,
    )
    return order, True
