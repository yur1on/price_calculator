"""Tenant-scoped client reads and writes; never accept organization from a form."""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404

from crm.models import CRMClient, CRMDevice

from .models import Organization, OrganizationMember


def require_client_write(member):
    if member.role not in (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN):
        raise PermissionDenied


def clients_for_organization(organization, query=""):
    queryset = CRMClient.objects.filter(organization=organization).annotate(
        devices_count=Count("devices", distinct=True),
    )
    query = query.strip()
    if query:
        condition = Q(name__icontains=query) | Q(phone__icontains=query)
        condition |= Q(devices__imei__icontains=query) | Q(devices__serial_number__icontains=query)
        digits = "".join(char for char in query if char.isdigit())
        if digits:
            condition |= Q(normalized_phone__icontains=digits)
        queryset = queryset.filter(condition)
    return queryset.distinct().order_by("name", "pk")


def client_for_organization(organization, pk):
    try:
        devices = CRMDevice.objects.filter(client_id=pk, client__organization=organization)
        return clients_for_organization(organization).prefetch_related(
            Prefetch("devices", queryset=devices),
        ).get(pk=pk)
    except CRMClient.DoesNotExist as exc:
        raise Http404 from exc


@transaction.atomic
def save_client_for_organization(*, organization, member, form, pk=None, intake_only=False):
    if not (intake_only and pk is None and member.role == OrganizationMember.Role.MASTER):
        require_client_write(member)
    allowed_roles = (OrganizationMember.Role.OWNER, OrganizationMember.Role.ADMIN)
    if intake_only and pk is None:
        allowed_roles += (OrganizationMember.Role.MASTER,)
    if not OrganizationMember.objects.select_for_update().filter(
        pk=member.pk, organization=organization, status=OrganizationMember.Status.APPROVED,
        role__in=allowed_roles,
        user__is_active=True, organization__is_active=True,
    ).exists():
        raise PermissionDenied
    if member.role == OrganizationMember.Role.MASTER:
        from .staff_services import approved_master
        if not intake_only or organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
            raise PermissionDenied
        approved_master(organization, member.user, member, lock=True)
    if pk is None:
        client = form.save(commit=False)
        client.organization = organization
    else:
        client = CRMClient.objects.select_for_update().filter(organization=organization, pk=pk).first()
        if client is None:
            raise Http404
        for field in form.Meta.fields:
            setattr(client, field, form.cleaned_data[field])
    client.save()
    return client
