from django.db import migrations

def preserve_receipt_rules(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION ti_receipt_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.quantity < 1 OR NEW.quantity > 1000 THEN
                    RAISE EXCEPTION 'receipt insertion delta must be 1..1000' USING ERRCODE = '23514';
                END IF;
            ELSE
                IF NEW.quantity < OLD.quantity OR NEW.quantity-OLD.quantity > 1000 THEN
                    RAISE EXCEPTION 'receipt quantity decrease or delta over 1000' USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END $fn$;
    """)

class Migration(migrations.Migration):
    dependencies=[("finance","0017_tenant_integrity")]
    # Keep the compatibility rule during rollback while the original schema remains.
    operations=[migrations.RunPython(preserve_receipt_rules,migrations.RunPython.noop)]
