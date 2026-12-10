"""Explicit organization onboarding; no legacy-role or data inference."""

from django.core.exceptions import ValidationError
from django.db import transaction

from crm.models import CRMDeviceType

from .models import Organization, OrganizationMember
from .repair_status_services import ensure_repair_statuses


DEFAULT_REPAIR_DEVICE_TYPES = ("Телефон", "Планшет", "Ноутбук", "Смарт-часы", "Телевизор")


@transaction.atomic
def create_organization_with_owner(*, slug, name, owner, business_type=Organization.BusinessType.DEVICE_REPAIR):
    """Create or verify one organization and its explicitly selected owner.

    Repeating the same request is safe. A conflicting slug or membership is not
    silently repurposed. A new repair workshop starts with its own device types.
    """
    if not owner or not owner.pk or not owner.is_active:
        raise ValidationError("Укажите существующего активного пользователя-владельца")
    candidate = Organization(slug=slug, name=name, business_type=business_type, is_active=True)
    candidate.full_clean(validate_unique=False, validate_constraints=False)
    slug = candidate.slug

    organization, created = Organization.objects.get_or_create(
        slug=slug, defaults={"name": name, "business_type": business_type, "is_active": True},
    )
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    if not created and (
        organization.name != name or organization.business_type != business_type or not organization.is_active
    ):
        raise ValidationError("Существующая организация не совпадает с запросом onboarding")
    if not created:
        member = OrganizationMember.objects.select_for_update().filter(
            organization=organization, user=owner,
        ).first()
        if member is None or (
            member.role != OrganizationMember.Role.OWNER
            or member.status != OrganizationMember.Status.APPROVED
        ):
            raise ValidationError("Существующая организация не принадлежит указанному владельцу")
        return organization, member

    ensure_repair_statuses(organization)
    if organization.business_type == Organization.BusinessType.DEVICE_REPAIR:
        CRMDeviceType.objects.bulk_create([
            CRMDeviceType(organization=organization, name=name, sort_order=position * 10)
            for position, name in enumerate(DEFAULT_REPAIR_DEVICE_TYPES, start=1)
        ])
    member = OrganizationMember.objects.create(
        organization=organization,
        user=owner,
        role=OrganizationMember.Role.OWNER,
        status=OrganizationMember.Status.APPROVED,
    )
    return organization, member
