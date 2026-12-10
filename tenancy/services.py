"""Schema-stage grant services. Runtime CRM authorization is a later stage."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    FinancialPermissionAudit, FinancialPermissionGrant, OrganizationMember,
    SupportAccessAudit, SupportAccessGrant,
)


def _approved_owner(organization, actor):
    if not organization.is_active or not getattr(actor, "is_authenticated", False) or not actor.is_active:
        raise PermissionDenied("Организация неактивна")
    member = OrganizationMember.objects.filter(
        organization=organization, user=actor,
        role=OrganizationMember.Role.OWNER,
        status=OrganizationMember.Status.APPROVED,
    ).first()
    if member is None:
        raise PermissionDenied("Требуется владелец организации")
    return member


def has_financial_permission(*, member, code):
    if code not in FinancialPermissionGrant.Code.values:
        return False
    member = OrganizationMember.objects.select_related("organization", "user").filter(pk=member.pk).first()
    if (
        member is None or member.status != OrganizationMember.Status.APPROVED
        or not member.organization.is_active or not member.user.is_active
    ):
        return False
    if member.role == OrganizationMember.Role.OWNER:
        return True
    if code in (
        FinancialPermissionGrant.Code.MANAGE_SERVICE_CATALOG,
        FinancialPermissionGrant.Code.MANAGE_AGREED_PRICE,
        FinancialPermissionGrant.Code.ACCEPT_CUSTOMER_PAYMENT,
        FinancialPermissionGrant.Code.VIEW_PAYMENT_HISTORY,
        FinancialPermissionGrant.Code.ISSUE_REPAIR,
        FinancialPermissionGrant.Code.MANAGE_WORKSHOP_SETTINGS,
    ) and member.role != OrganizationMember.Role.ADMIN:
        return False
    return FinancialPermissionGrant.objects.filter(member=member, code=code, is_active=True).exists()


@transaction.atomic
def set_financial_permission(*, organization, actor, member, code, active):
    _approved_owner(organization, actor)
    member = OrganizationMember.objects.select_for_update().get(pk=member.pk, organization=organization)
    if member.status != OrganizationMember.Status.APPROVED or member.role == OrganizationMember.Role.OWNER:
        raise ValidationError("Разрешение выдаётся одобренному ADMIN или MASTER")
    if code not in FinancialPermissionGrant.Code.values:
        raise ValidationError("Неизвестное финансовое разрешение")
    active = bool(active)
    if active and code in (
        FinancialPermissionGrant.Code.MANAGE_SERVICE_CATALOG,
        FinancialPermissionGrant.Code.MANAGE_AGREED_PRICE,
        FinancialPermissionGrant.Code.ACCEPT_CUSTOMER_PAYMENT,
        FinancialPermissionGrant.Code.VIEW_PAYMENT_HISTORY,
        FinancialPermissionGrant.Code.ISSUE_REPAIR,
        FinancialPermissionGrant.Code.MANAGE_WORKSHOP_SETTINGS,
    ) and member.role != OrganizationMember.Role.ADMIN:
        raise PermissionDenied("Это право можно предоставить только администратору")
    grant = FinancialPermissionGrant.objects.select_for_update().filter(member=member, code=code).first()
    if grant is None:
        if not active:
            return None
        grant = FinancialPermissionGrant.objects.create(member=member, code=code, granted_by=actor)
    elif grant.is_active == active:
        return grant
    else:
        grant.is_active = active
        if active:
            grant.granted_by = actor
            grant.granted_at = timezone.now()
            grant.revoked_by = None
            grant.revoked_at = None
        else:
            grant.revoked_by = actor
            grant.revoked_at = timezone.now()
        grant.save()
    FinancialPermissionAudit.objects.create(
        grant=grant, organization=organization, actor=actor,
        action=FinancialPermissionAudit.Action.GRANTED if active else FinancialPermissionAudit.Action.REVOKED,
    )
    return grant


@transaction.atomic
def grant_support_access(*, organization, actor, support_user, expires_at):
    owner = _approved_owner(organization, actor)
    if expires_at <= timezone.now():
        raise ValidationError("Срок доступа должен быть в будущем")
    grant = SupportAccessGrant.objects.create(
        organization=organization, authorized_by=owner, support_user=support_user, expires_at=expires_at,
    )
    SupportAccessAudit.objects.create(
        grant=grant, organization=organization, actor=actor, action=SupportAccessAudit.Action.GRANTED,
    )
    return grant


@transaction.atomic
def revoke_support_access(*, organization, actor, grant):
    _approved_owner(organization, actor)
    grant = SupportAccessGrant.objects.select_for_update().get(pk=grant.pk, organization=organization)
    if grant.revoked_at is None:
        grant.revoked_at = timezone.now()
        grant.revoked_by = actor
        grant.save(update_fields=["revoked_at", "revoked_by"])
        SupportAccessAudit.objects.create(
            grant=grant, organization=organization, actor=actor, action=SupportAccessAudit.Action.REVOKED,
        )
    return grant


@transaction.atomic
def record_support_action(*, organization, support_user, grant, description):
    grant = SupportAccessGrant.objects.select_for_update().select_related("organization").get(
        pk=grant.pk, organization=organization, support_user=support_user,
    )
    if not grant.is_effective():
        raise PermissionDenied("Доступ поддержки истёк или отозван")
    return SupportAccessAudit.objects.create(
        grant=grant, organization=organization, actor=support_user,
        action=SupportAccessAudit.Action.USED, description=description,
    )
