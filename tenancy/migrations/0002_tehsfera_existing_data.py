from django.db import migrations

def bind_existing(apps, schema_editor):
    alias = schema_editor.connection.alias
    Organization = apps.get_model("tenancy", "Organization")
    Member = apps.get_model("tenancy", "OrganizationMember")
    Employee = apps.get_model("finance", "Employee")
    User = apps.get_model("auth", "User")
    org, _ = Organization.objects.using(alias).get_or_create(slug="tehsfera", defaults={"name":"Техсфера"})
    for model in apps.get_models():
        if model._meta.app_label in {"crm", "finance", "repairs"} and any(f.name=="organization" for f in model._meta.fields):
            model.objects.using(alias).filter(organization__isnull=True).update(organization_id=org.pk)
    Profile = apps.get_model("accounts", "AccountProfile")
    for user in User.objects.using(alias).filter(is_active=True):
        profile = Profile.objects.using(alias).filter(user_id=user.pk).first()
        employee = Employee.objects.using(alias).filter(user_id=user.pk, is_active=True).first()
        role = None
        if user.is_superuser or employee and employee.is_owner:
            role = "owner"
        elif profile and profile.role=="admin":
            role = "admin"
        elif employee and (not profile or profile.role=="master" and profile.approval_status=="approved"):
            role = "master"
        if role:
            Member.objects.using(alias).get_or_create(
                organization_id=org.pk, user_id=user.pk,
                defaults={"employee_id":employee.pk if employee else None,
                          "role":role, "status":"approved", "had_approved_access":True},
            )

class Migration(migrations.Migration):
    dependencies = [
        ("tenancy","0001_initial"),
        ("crm","0014_crmbrand_organization_crmclient_organization_and_more"),
        ("finance","0016_distributedexpense_organization_and_more"),
        ("repairs","0014_appointment_organization_bookingblock_organization_and_more"),
        ("accounts","0003_accountprofile_referral_partner"),
    ]
    operations = [migrations.RunPython(bind_existing, migrations.RunPython.noop)]
