"""Preserve online booking and legacy writes in the single TEHSFERA organization."""
from django.db.models.signals import pre_save
from django.dispatch import receiver

@receiver(pre_save)
def assign_workshop(sender, instance, raw=False, using="default", **kwargs):
    if raw or sender._meta.app_label not in {"crm", "finance", "repairs"}:
        return
    if not any(field.name == "organization" for field in sender._meta.fields):
        return
    if instance.organization_id is not None:
        return
    from .models import Organization
    instance.organization_id = Organization.objects.using(using).filter(slug="tehsfera").values_list("pk", flat=True).first()

def ensure_legacy_member(user):
    """Enroll an existing authorized TEHSFERA staff account exactly once."""
    from django.db import transaction
    from accounts.access import is_tehsfera_admin, master_employee
    from finance.models import Employee
    from .models import Organization, OrganizationMember, FinancialPermissionGrant
    org = Organization.objects.get(slug="tehsfera")
    existing = OrganizationMember.objects.filter(organization=org,user=user).first()
    if existing is not None or not user.is_active:
        return existing
    employee = Employee.objects.filter(user=user,is_active=True).first()
    role = None
    if user.is_superuser or employee and employee.is_owner:
        role = OrganizationMember.Role.OWNER
    elif is_tehsfera_admin(user) or user.is_staff and user.has_module_perms("finance"):
        role = OrganizationMember.Role.ADMIN
    elif master_employee(user):
        role = OrganizationMember.Role.MASTER
    if role is None:
        return None
    with transaction.atomic():
        member,created = OrganizationMember.objects.get_or_create(
            organization=org,user=user,
            defaults={"role":role,"status":"approved","had_approved_access":True,"employee":employee},
        )
        if created and role==OrganizationMember.Role.ADMIN:
            FinancialPermissionGrant.objects.bulk_create([
                FinancialPermissionGrant(member=member,code=code,granted_by=user,is_active=True)
                for code in FinancialPermissionGrant.Code.values
            ])
    return member
