from django.db import migrations


def install_guard(apps, schema_editor):
    Member = apps.get_model("tenancy", "OrganizationMember")
    from django.db.models import F
    if Member.objects.using(schema_editor.connection.alias).filter(employee__isnull=False).exclude(employee__organization_id=F("organization_id")).exists():
        raise RuntimeError("Membership employee organization mismatch requires review.")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE FUNCTION tehsfera_member_employee_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN
                IF NEW.employee_id IS NOT NULL AND
                   (SELECT organization_id FROM finance_employee WHERE id=NEW.employee_id FOR SHARE)
                   IS DISTINCT FROM NEW.organization_id THEN
                    RAISE EXCEPTION 'membership employee organization mismatch' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END $fn$;
            CREATE TRIGGER tehsfera_member_employee_guard
            BEFORE INSERT OR UPDATE OF organization_id,employee_id ON tenancy_organizationmember
            FOR EACH ROW EXECUTE FUNCTION tehsfera_member_employee_guard();
        """)


def remove_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER IF EXISTS tehsfera_member_employee_guard ON tenancy_organizationmember")
        schema_editor.execute("DROP FUNCTION IF EXISTS tehsfera_member_employee_guard()")


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0007_existing_repair_workflow")]
    operations = [migrations.RunPython(install_guard, remove_guard)]
