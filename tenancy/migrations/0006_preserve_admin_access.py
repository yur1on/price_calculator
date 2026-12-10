from django.db import migrations

CODES = (
    "view_finance","manage_income_expense","view_all_payroll","manage_payroll",
    "manage_purchasing","manage_service_catalog","manage_agreed_price",
    "accept_customer_payment","view_payment_history","issue_repair",
    "manage_workshop_settings","manage_repairs",
)
def grant_existing_admins(apps,schema_editor):
    alias=schema_editor.connection.alias
    Member=apps.get_model("tenancy","OrganizationMember")
    Grant=apps.get_model("tenancy","FinancialPermissionGrant")
    for member in Member.objects.using(alias).filter(role="admin",status="approved"):
        owner=Member.objects.using(alias).filter(organization_id=member.organization_id,role="owner").first()
        if owner:
            for code in CODES:
                Grant.objects.using(alias).get_or_create(member_id=member.pk,code=code,
                    defaults={"granted_by_id":owner.user_id,"is_active":True})

class Migration(migrations.Migration):
    dependencies=[("tenancy","0005_repair_work_guards")]
    operations=[migrations.RunPython(grant_existing_admins,migrations.RunPython.noop)]
