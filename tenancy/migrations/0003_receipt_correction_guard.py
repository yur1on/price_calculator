"""Preserve the original stock purchase and its items after a correction.

The PostgreSQL implementation is from Tehsfera SaaS tenancy.0044.
SQLite gets equivalent triggers for the combined local installation.
"""

from django.db import migrations


def add_postgres_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("""
            CREATE FUNCTION ti_stock_receipt_correction_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN
                IF TG_OP <> 'INSERT' THEN
                    RAISE EXCEPTION 'stock receipt corrections are immutable' USING ERRCODE = '23514';
                END IF;
                IF (SELECT organization_id FROM finance_stockreceipt WHERE id = NEW.original_receipt_id) IS DISTINCT FROM NEW.organization_id
                   OR (SELECT organization_id FROM finance_stockreceipt WHERE id = NEW.replacement_receipt_id) IS DISTINCT FROM NEW.organization_id THEN
                    RAISE EXCEPTION 'stock receipt correction crosses organization' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END $fn$;
            CREATE TRIGGER ti_stock_receipt_correction_guard
            BEFORE INSERT OR UPDATE OR DELETE ON tenancy_stockreceiptcorrection
            FOR EACH ROW EXECUTE FUNCTION ti_stock_receipt_correction_guard();
            CREATE FUNCTION ti_corrected_receipt_frozen() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN
                IF EXISTS (SELECT 1 FROM tenancy_stockreceiptcorrection WHERE original_receipt_id = OLD.id) THEN
                    RAISE EXCEPTION 'corrected original receipt is immutable' USING ERRCODE = '23514';
                END IF;
                IF TG_OP = 'DELETE' THEN
                    RETURN OLD;
                END IF;
                RETURN NEW;
            END $fn$;
            CREATE TRIGGER ti_corrected_receipt_frozen
            BEFORE UPDATE OR DELETE ON finance_stockreceipt
            FOR EACH ROW EXECUTE FUNCTION ti_corrected_receipt_frozen();
            CREATE FUNCTION ti_corrected_item_frozen() RETURNS trigger LANGUAGE plpgsql AS $fn$
            DECLARE target_receipt_id bigint;
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    target_receipt_id := OLD.receipt_id;
                ELSE
                    target_receipt_id := NEW.receipt_id;
                END IF;
                IF EXISTS (SELECT 1 FROM tenancy_stockreceiptcorrection WHERE original_receipt_id = target_receipt_id) THEN
                    RAISE EXCEPTION 'items of corrected receipt are immutable' USING ERRCODE = '23514';
                END IF;
                IF TG_OP = 'DELETE' THEN
                    RETURN OLD;
                END IF;
                RETURN NEW;
            END $fn$;
            CREATE TRIGGER ti_corrected_item_frozen
            BEFORE INSERT OR UPDATE OR DELETE ON finance_partitem
            FOR EACH ROW EXECUTE FUNCTION ti_corrected_item_frozen();
            CREATE FUNCTION ti_corrected_receipt_payment_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
            DECLARE locked_receipt_id bigint;
            BEGIN
                IF NEW.receipt_id IS NOT NULL THEN
                    SELECT id INTO locked_receipt_id FROM finance_stockreceipt
                    WHERE id = NEW.receipt_id FOR KEY SHARE;
                    IF EXISTS (
                        SELECT 1 FROM tenancy_stockreceiptcorrection WHERE original_receipt_id = NEW.receipt_id
                    ) THEN
                        RAISE EXCEPTION 'payment cannot target corrected original receipt' USING ERRCODE = '23514';
                    END IF;
                END IF;
                RETURN NEW;
            END $fn$;
            CREATE TRIGGER ti_corrected_receipt_payment_guard
            BEFORE INSERT OR UPDATE OF receipt_id ON finance_supplierpayment
            FOR EACH ROW EXECUTE FUNCTION ti_corrected_receipt_payment_guard();
        """)


def remove_postgres_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER IF EXISTS ti_corrected_receipt_payment_guard ON finance_supplierpayment")
        cursor.execute("DROP FUNCTION IF EXISTS ti_corrected_receipt_payment_guard()")
        cursor.execute("DROP TRIGGER IF EXISTS ti_corrected_item_frozen ON finance_partitem")
        cursor.execute("DROP FUNCTION IF EXISTS ti_corrected_item_frozen()")
        cursor.execute("DROP TRIGGER IF EXISTS ti_corrected_receipt_frozen ON finance_stockreceipt")
        cursor.execute("DROP FUNCTION IF EXISTS ti_corrected_receipt_frozen()")
        cursor.execute("DROP TRIGGER IF EXISTS ti_stock_receipt_correction_guard ON tenancy_stockreceiptcorrection")
        cursor.execute("DROP FUNCTION IF EXISTS ti_stock_receipt_correction_guard()")


def _sqlite_guards():
    corrections = "tenancy_stockreceiptcorrection"
    receipt = "finance_stockreceipt"
    item = "finance_partitem"
    payment = "finance_supplierpayment"
    corrected = "EXISTS (SELECT 1 FROM tenancy_stockreceiptcorrection WHERE original_receipt_id = {})"
    same_tenant = "(SELECT organization_id FROM finance_stockreceipt WHERE id = NEW.{}) IS NOT NEW.organization_id"
    crosses_tenant = " OR ".join(same_tenant.format(field) for field in ("original_receipt_id", "replacement_receipt_id"))
    immutable = "stock receipt corrections are immutable"
    frozen_receipt = "corrected original receipt is immutable"
    frozen_items = "items of corrected receipt are immutable"
    invalid_payment = "payment cannot target corrected original receipt"
    return (
        ("ti_stock_receipt_correction_insert", corrections, "INSERT", crosses_tenant,
         "stock receipt correction crosses organization"),
        ("ti_stock_receipt_correction_update", corrections, "UPDATE", "1", immutable),
        ("ti_stock_receipt_correction_delete", corrections, "DELETE", "1", immutable),
        ("ti_corrected_receipt_update", receipt, "UPDATE", corrected.format("OLD.id"), frozen_receipt),
        ("ti_corrected_receipt_delete", receipt, "DELETE", corrected.format("OLD.id"), frozen_receipt),
        ("ti_corrected_item_insert", item, "INSERT", corrected.format("NEW.receipt_id"), frozen_items),
        ("ti_corrected_item_update", item, "UPDATE", corrected.format("OLD.receipt_id"), frozen_items),
        ("ti_corrected_item_delete", item, "DELETE", corrected.format("OLD.receipt_id"), frozen_items),
        ("ti_corrected_receipt_payment_insert", payment, "INSERT", corrected.format("NEW.receipt_id"), invalid_payment),
        ("ti_corrected_receipt_payment_update", payment, "UPDATE OF receipt_id", corrected.format("NEW.receipt_id"), invalid_payment),
    )


def install(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        add_postgres_guard(apps, schema_editor)
    elif schema_editor.connection.vendor == "sqlite":
        with schema_editor.connection.cursor() as cursor:
            for name, table, action, condition, message in _sqlite_guards():
                cursor.execute(f"""
                    CREATE TRIGGER {name} BEFORE {action} ON {table}
                    WHEN {condition}
                    BEGIN SELECT RAISE(ABORT, '{message}'); END;
                """)


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        remove_postgres_guard(apps, schema_editor)
    elif schema_editor.connection.vendor == "sqlite":
        with schema_editor.connection.cursor() as cursor:
            for name, _, _, _, _ in _sqlite_guards():
                cursor.execute(f"DROP TRIGGER IF EXISTS {name}")


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0002_tehsfera_existing_data")]
    operations = [migrations.RunPython(install, uninstall)]
