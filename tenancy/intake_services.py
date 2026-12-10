"""Atomic, fail-closed tenant intake. No legacy order view or notification hooks."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from crm.forms import ClientForm
from crm.models import CRMClient, CRMDevice, CRMOrder
from finance.models import Employee

from .client_services import save_client_for_organization
from .models import Organization, OrganizationMember, TenantDeviceCode
from .device_code_services import encrypt_device_code
from .staff_services import approved_master
from .work_policy_services import repair_tasks_enabled


FORBIDDEN_RELATIONS = (
    "employee", "employee_id", "appointment", "source_appointment", "source_appointment_id",
    "warranty_source", "warranty_source_order", "warranty_source_order_id",
    "finance_repair", "finance_repair_id", "issue_template", "work_items", "parts",
)


def require_intake_create(organization, user, member):
    if member.role == OrganizationMember.Role.MASTER:
        if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
            raise PermissionDenied
        return approved_master(organization, user, member)
    if member.role not in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN):
        raise PermissionDenied
    if not OrganizationMember.objects.filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        user__is_active=True, organization__is_active=True,
    ).exists():
        raise PermissionDenied
    return member


@transaction.atomic
def create_order_for_organization(*, organization, user, member, data):
    """Re-read every authority and FK inside the same transaction as the counter."""
    if any(data.get(key) for key in FORBIDDEN_RELATIONS):
        raise ValidationError("Недопустимая связанная операция при приёмке.")
    # Serialize intake with a settings toggle. Every tenant intake path shares
    # this service, so the version is decided once and stored on the order.
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    work_policy_version = 2 if repair_tasks_enabled(organization) else 1
    from .work_policy_services import new_repair_enabled
    new_system = new_repair_enabled(organization)
    ciphertext = encrypt_device_code(data.get("unlock_code"))
    locked_member = OrganizationMember.objects.select_for_update().filter(
        pk=member.pk, organization=organization, user=user,
        status=OrganizationMember.Status.APPROVED,
        role__in=(OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN, OrganizationMember.Role.MASTER),
        user__is_active=True, organization__is_active=True,
    ).first()
    if locked_member is None:
        raise PermissionDenied
    if locked_member.role == OrganizationMember.Role.MASTER:
        if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
            raise PermissionDenied
        approved_master(organization, user, locked_member, lock=True)
    assignee = data.get("assignee")
    employee = None
    if assignee is not None:
        target = OrganizationMember.objects.select_for_update(of=("self",)).select_related("user", "employee").filter(
            pk=assignee.pk, organization=organization, status=OrganizationMember.Status.APPROVED,
            role__in=(OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER), user__is_active=True,
        ).first()
        if target is None:
            raise ValidationError("Выберите действующего мастера этой мастерской.")
        if target.role == OrganizationMember.Role.OWNER and target.employee_id is None:
            target.employee = Employee.objects.create(
                organization=organization, name=(target.user.get_full_name() or target.user.username)[:120],
                is_owner=True, default_percent=0,
            )
            target.save(update_fields=["employee", "updated_at"])
        employee = target.employee
        if (employee is None or employee.organization_id != organization.pk
                or not employee.is_active or employee.user_id not in (None, target.user_id)
                or employee.is_owner != (target.role == OrganizationMember.Role.OWNER)):
            raise ValidationError("Выберите действующего мастера этой мастерской.")

    selected_client = data.get("existing_client")
    selected_device = data.get("existing_device")
    if selected_client:
        client = CRMClient.objects.select_for_update().filter(
            pk=selected_client.pk, organization=organization,
        ).first()
        if client is None:
            raise Http404
    else:
        client_form = ClientForm({
            "name": data.get("client_name", ""), "phone": data.get("phone", ""),
            "additional_phone": data.get("additional_phone", ""),
            "email": data.get("email", ""), "city": data.get("city", ""),
            "note": data.get("client_note", ""), "source": data.get("source", ""),
        })
        if not client_form.is_valid():
            raise ValidationError("Некорректные данные клиента.")
        client = save_client_for_organization(
            organization=organization, member=locked_member, form=client_form, intake_only=True,
        )

    if selected_device:
        device = CRMDevice.objects.select_for_update().filter(
            pk=selected_device.pk, client=client, client__organization=organization,
        ).first()
        if device is None:
            raise Http404
    else:
        device_type = (data.get("device_type") or "").strip()
        if not device_type:
            raise ValidationError("Не указан тип устройства.")
        device = CRMDevice.objects.create(
            client=client, device_type=device_type, brand=data.get("brand", ""),
            model=data.get("device_model", ""), imei=data.get("imei", ""),
            serial_number=data.get("serial_number", ""), color=data.get("color", ""),
            condition=data.get("condition", ""), included_items=data.get("included_items", ""),
            note=data.get("device_note", ""),
        )

    issue = (data.get("issue_description") or "").strip()
    if not issue:
        raise ValidationError("Не указана причина обращения.")
    # CRMOrder.save() reserves the existing per-organization counter under a
    # PostgreSQL row lock. Its number and this order share our outer atomic.
    order = CRMOrder.objects.create(
        organization=organization, client=client, device=device,
        work_policy_version=work_policy_version,
        employee=employee, order_type=data.get("order_type") or CRMOrder.Type.PAID,
        agreed_price=0,
        initial_price=data.get("agreed_price"),
        estimated_work_minutes_snapshot=data.get("estimated_work_minutes_snapshot") or 60,
        accepted_at=data.get("accepted_at") or timezone.now(),
        issue_description=issue, internal_note=data.get("internal_note", ""),
        warranty_days=data.get("warranty_days") or 0,
        condition_on_intake=data.get("condition", ""),
        accessories_on_intake=data.get("included_items", ""),
    )
    if new_system:
        from .models import ExperimentalRepairWorkspace
        ExperimentalRepairWorkspace.objects.create(organization=organization, order=order, created_by=user)
    if ciphertext:
        TenantDeviceCode.objects.create(organization=organization, order=order, ciphertext=ciphertext)
    return order
