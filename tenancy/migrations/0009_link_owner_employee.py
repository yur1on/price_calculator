from django.db import migrations


def link_owner_employee(apps, schema_editor):
    Member = apps.get_model('tenancy', 'OrganizationMember')
    Employee = apps.get_model('finance', 'Employee')
    for member in Member.objects.filter(role='owner', status='approved', employee__isnull=True).select_related('user'):
        candidates = list(Employee.objects.filter(organization_id=member.organization_id, is_owner=True,
                                                  tenant_membership__isnull=True).order_by('pk')[:2])
        if len(candidates) > 1:
            # Ambiguous historical identities require review; never pick one silently.
            continue
        employee = candidates[0] if candidates else Employee.objects.create(
            organization_id=member.organization_id,
            name=((f"{getattr(member.user, 'first_name', '')} {getattr(member.user, 'last_name', '')}".strip()) or member.user.username)[:120],
            default_percent=0, is_owner=True, is_active=True,
        )
        member.employee_id = employee.pk
        member.save(update_fields=['employee'])


class Migration(migrations.Migration):
    dependencies = [('finance', '0023_employee_phone'), ('tenancy', '0008_member_employee_integrity')]
    operations = [migrations.RunPython(link_owner_employee, migrations.RunPython.noop)]
