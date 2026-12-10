"""DB safeguards adapted from finance.0016 and crm.0018 in Tehsfera SaaS.

The new schema is installed before any guards. The preflight rejects inconsistent
rows without backfilling, and supports SQLite and PostgreSQL.
"""

from django.db import migrations


ROOTS = (
    "crm_crmclient", "crm_crmorder", "finance_employee", "finance_repairfinance",
    "finance_supplier", "finance_partcatalog", "finance_stockreceipt",
    "repairs_appointment",
)

# (table, organization expression, [(FK column, referenced organization expression)])
EDGES = (
    ("crm_crmorder", "organization_id", (
        ("client_id", "SELECT organization_id FROM crm_crmclient WHERE id = {fk}"),
        ("device_id", "SELECT c.organization_id FROM crm_crmdevice d JOIN crm_crmclient c ON c.id = d.client_id WHERE d.id = {fk}"),
        ("employee_id", "SELECT organization_id FROM finance_employee WHERE id = {fk}"),
        ("finance_repair_id", "SELECT organization_id FROM finance_repairfinance WHERE id = {fk}"),
        ("source_appointment_id", "SELECT organization_id FROM repairs_appointment WHERE id = {fk}"),
        ("warranty_source_order_id", "SELECT organization_id FROM crm_crmorder WHERE id = {fk}"),
    )),
    ("finance_repairfinance", "organization_id", (
        ("employee_id", "SELECT organization_id FROM finance_employee WHERE id = {fk}"),
    )),
    ("finance_stockreceipt", "organization_id", (
        ("supplier_id", "SELECT organization_id FROM finance_supplier WHERE id = {fk}"),
        ("part_id", "SELECT organization_id FROM finance_partcatalog WHERE id = {fk}"),
    )),
    ("crm_crmorderpartusage", "(SELECT organization_id FROM crm_crmorder WHERE id = order_id)", (
        ("part_item_id", "SELECT r.organization_id FROM finance_partitem i JOIN finance_stockreceipt r ON r.id = i.receipt_id WHERE i.id = {fk}"),
        ("finance_repair_id", "SELECT organization_id FROM finance_repairfinance WHERE id = {fk}"),
    )),
    ("finance_repairpart", "(SELECT organization_id FROM finance_repairfinance WHERE id = repair_id)", (
        ("part_item_id", "SELECT r.organization_id FROM finance_partitem i JOIN finance_stockreceipt r ON r.id = i.receipt_id WHERE i.id = {fk}"),
    )),
)


def _sql_expr(expr, prefix):
    if expr == "organization_id":
        return f"{prefix}.organization_id"
    return expr.replace("order_id", f"{prefix}.order_id").replace("repair_id", f"{prefix}.repair_id")


def _edge_conditions(table, source, links, prefix, postgres):
    left = _sql_expr(source, prefix)
    comparator = "IS DISTINCT FROM" if postgres else "IS NOT"
    for column, lookup in links:
        right = f"({lookup.format(fk=f'{prefix}.{column}')})"
        yield f"{prefix}.{column} IS NOT NULL AND {left} {comparator} {right}"


def _preflight(cursor, postgres):
    cursor.execute("SELECT COUNT(*) FROM finance_stockreceipt r WHERE r.quantity != "
                   "(SELECT COUNT(*) FROM finance_partitem i WHERE i.receipt_id = r.id)")
    if cursor.fetchone()[0]:
        raise RuntimeError("StockReceipt/PartItem count mismatch; migration refused")
    for table, source, links in EDGES:
        for condition in _edge_conditions(table, source, links, "t", postgres):
            cursor.execute(f"SELECT COUNT(*) FROM {table} t WHERE {condition}")
            if cursor.fetchone()[0]:
                raise RuntimeError(f"Cross-tenant historical relationship in {table}: {condition}")
    cursor.execute("SELECT COUNT(*) FROM crm_crmorder o JOIN crm_crmdevice d ON d.id = o.device_id "
                   "WHERE o.client_id != d.client_id")
    if cursor.fetchone()[0]:
        raise RuntimeError("Existing CRMOrder.device.client mismatch; migration refused")
    comparator = "IS DISTINCT FROM" if postgres else "IS NOT"
    cursor.execute("SELECT COUNT(*) FROM crm_crmdevice d JOIN crm_crmclient c ON c.id=d.client_id "
                   "WHERE c.organization_id IS NOT NULL AND EXISTS "
                   "(SELECT 1 FROM crm_crmorder o WHERE o.device_id=d.id AND "
                   f"o.organization_id {comparator} c.organization_id)")
    if cursor.fetchone()[0]:
        raise RuntimeError("Existing CRMDevice/CRMOrder organization mismatch; migration refused")


def _postgres(cursor):
    for table in ROOTS:
        cursor.execute(f"""
            CREATE FUNCTION ti_{table}() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN
                IF TG_OP = 'UPDATE' AND NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN
                    RAISE EXCEPTION 'organization_id is immutable on {table}' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END $fn$;
            CREATE TRIGGER ti_{table} BEFORE UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION ti_{table}();
        """)
    for table, source, links in EDGES:
        conditions = list(_edge_conditions(table, source, links, "NEW", True))
        body = "\n".join(
            f"IF {condition} THEN RAISE EXCEPTION 'tenant relationship violation on {table}' USING ERRCODE = '23514'; END IF;"
            for condition in conditions
        )
        cursor.execute(f"""
            CREATE FUNCTION ti_links_{table}() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN {body} RETURN NEW; END $fn$;
            CREATE TRIGGER ti_links_{table} BEFORE INSERT OR UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION ti_links_{table}();
        """)
    cursor.execute("""
        CREATE FUNCTION ti_device() RETURNS trigger LANGUAGE plpgsql AS $fn$
        DECLARE previous_org bigint;
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.client_id IS DISTINCT FROM OLD.client_id THEN
                SELECT organization_id INTO previous_org FROM crm_crmclient WHERE id=OLD.client_id;
                IF previous_org IS NOT NULL OR
                   (SELECT organization_id FROM crm_crmclient WHERE id=NEW.client_id) IS NOT NULL OR
                   EXISTS (SELECT 1 FROM crm_crmorder WHERE device_id=NEW.id AND client_id!=NEW.client_id)
                THEN RAISE EXCEPTION 'unsafe device client reassignment' USING ERRCODE = '23514'; END IF;
            END IF;
            RETURN NEW;
        END $fn$;
        CREATE TRIGGER ti_device BEFORE UPDATE OF client_id ON crm_crmdevice
        FOR EACH ROW EXECUTE FUNCTION ti_device();
        CREATE FUNCTION ti_order_device() RETURNS trigger LANGUAGE plpgsql AS $fn$
        BEGIN
            IF NEW.client_id IS DISTINCT FROM (SELECT client_id FROM crm_crmdevice WHERE id=NEW.device_id FOR SHARE)
            THEN RAISE EXCEPTION 'order client/device mismatch' USING ERRCODE = '23514'; END IF;
            RETURN NEW;
        END $fn$;
        CREATE TRIGGER ti_order_device BEFORE INSERT OR UPDATE OF client_id,device_id ON crm_crmorder
        FOR EACH ROW EXECUTE FUNCTION ti_order_device();
    """)
    cursor.execute("""
        CREATE FUNCTION ti_receipt_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.quantity < 1 OR NEW.quantity > 1000 THEN
                    RAISE EXCEPTION 'receipt insertion delta must be 1..1000' USING ERRCODE = '23514'; END IF;
            ELSE
                IF NEW.quantity < OLD.quantity OR NEW.quantity-OLD.quantity > 1000 THEN
                    RAISE EXCEPTION 'receipt quantity decrease or delta over 1000' USING ERRCODE = '23514'; END IF;
                IF NEW.supplier_id IS DISTINCT FROM OLD.supplier_id OR
                   NEW.part_id IS DISTINCT FROM OLD.part_id OR
                   NEW.unit_cost IS DISTINCT FROM OLD.unit_cost THEN
                    IF EXISTS (SELECT 1 FROM finance_partitem WHERE receipt_id=OLD.id) THEN
                        RAISE EXCEPTION 'receipt purchasing data is immutable after instance creation' USING ERRCODE = '23514';
                    END IF;
                END IF;
            END IF;
            RETURN NEW;
        END $fn$;
        CREATE TRIGGER ti_receipt_guard BEFORE INSERT OR UPDATE ON finance_stockreceipt
        FOR EACH ROW EXECUTE FUNCTION ti_receipt_guard();
        CREATE FUNCTION ti_receipt_generate() RETURNS trigger LANGUAGE plpgsql AS $fn$
        DECLARE delta integer;
        BEGIN
            IF TG_OP='INSERT' THEN delta:=NEW.quantity;
            ELSE delta:=NEW.quantity-OLD.quantity; END IF;
            IF delta > 0 THEN
                INSERT INTO finance_partitem(receipt_id,status,warehouse_issue_id,created_at)
                SELECT NEW.id,'in_stock',NULL,CURRENT_TIMESTAMP FROM generate_series(1,delta);
            END IF;
            RETURN NULL;
        END $fn$;
        CREATE TRIGGER ti_receipt_generate AFTER INSERT OR UPDATE OF quantity ON finance_stockreceipt
        FOR EACH ROW EXECUTE FUNCTION ti_receipt_generate();
        CREATE FUNCTION ti_item_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
        DECLARE allowed integer;
        BEGIN
            IF TG_OP='DELETE' THEN RAISE EXCEPTION 'PartItem deletion is forbidden' USING ERRCODE = '23514'; END IF;
            IF TG_OP='UPDATE' THEN
                IF NEW.receipt_id IS DISTINCT FROM OLD.receipt_id THEN
                    RAISE EXCEPTION 'PartItem receipt is immutable' USING ERRCODE = '23514'; END IF;
            ELSE
                SELECT quantity INTO allowed FROM finance_stockreceipt WHERE id=NEW.receipt_id FOR UPDATE;
                IF (SELECT COUNT(*) FROM finance_partitem WHERE receipt_id=NEW.receipt_id) >= allowed THEN
                    RAISE EXCEPTION 'PartItem count exceeds receipt quantity' USING ERRCODE = '23514'; END IF;
            END IF;
            RETURN NEW;
        END $fn$;
        CREATE TRIGGER ti_item_guard BEFORE INSERT OR UPDATE OR DELETE ON finance_partitem
        FOR EACH ROW EXECUTE FUNCTION ti_item_guard();
    """)


def _sqlite(cursor):
    for table in ROOTS:
        cursor.execute(f"""
            CREATE TRIGGER ti_{table} BEFORE UPDATE OF organization_id ON {table}
            WHEN NEW.organization_id IS NOT OLD.organization_id
            BEGIN SELECT RAISE(ABORT,'organization_id is immutable'); END
        """)
    for table, source, links in EDGES:
        conditions = list(_edge_conditions(table, source, links, "NEW", False))
        for operation in ("INSERT", "UPDATE"):
            cursor.execute(f"""
                CREATE TRIGGER ti_links_{table}_{operation.lower()} BEFORE {operation} ON {table}
                WHEN {' OR '.join(f'({condition})' for condition in conditions)}
                BEGIN SELECT RAISE(ABORT,'tenant relationship violation'); END
            """)
    cursor.execute("""
        CREATE TRIGGER ti_device BEFORE UPDATE OF client_id ON crm_crmdevice
        WHEN NEW.client_id IS NOT OLD.client_id AND (
            (SELECT organization_id FROM crm_crmclient WHERE id=OLD.client_id) IS NOT NULL OR
            (SELECT organization_id FROM crm_crmclient WHERE id=NEW.client_id) IS NOT NULL OR
            EXISTS (SELECT 1 FROM crm_crmorder WHERE device_id=NEW.id AND client_id!=NEW.client_id))
        BEGIN SELECT RAISE(ABORT,'unsafe device client reassignment'); END
    """)
    for operation in ("INSERT", "UPDATE"):
        cursor.execute(f"""
            CREATE TRIGGER ti_order_device_{operation.lower()} BEFORE {operation} ON crm_crmorder
            WHEN NEW.client_id IS NOT (SELECT client_id FROM crm_crmdevice WHERE id=NEW.device_id)
            BEGIN SELECT RAISE(ABORT,'order client/device mismatch'); END
        """)
    cursor.execute("""
        CREATE TRIGGER ti_receipt_guard_insert BEFORE INSERT ON finance_stockreceipt
        WHEN NEW.quantity < 1 OR NEW.quantity > 1000
        BEGIN SELECT RAISE(ABORT,'receipt insertion delta must be 1..1000'); END
    """)
    cursor.execute("""
        CREATE TRIGGER ti_receipt_guard_update BEFORE UPDATE ON finance_stockreceipt
        WHEN NEW.quantity < OLD.quantity OR NEW.quantity-OLD.quantity > 1000 OR
             ((NEW.supplier_id IS NOT OLD.supplier_id OR NEW.part_id IS NOT OLD.part_id OR
               NEW.unit_cost IS NOT OLD.unit_cost) AND
              EXISTS (SELECT 1 FROM finance_partitem WHERE receipt_id=OLD.id))
        BEGIN SELECT RAISE(ABORT,'invalid receipt quantity or purchasing data change'); END
    """)
    # A three-digit Cartesian product avoids SQLite recursive-CTE depth limits.
    digits = "(SELECT 0 n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL SELECT 8 UNION ALL SELECT 9)"
    for operation, delta in (("INSERT", "NEW.quantity"), ("UPDATE OF quantity", "NEW.quantity-OLD.quantity")):
        name = "insert" if operation == "INSERT" else "update"
        cursor.execute(f"""
            CREATE TRIGGER ti_receipt_generate_{name} AFTER {operation} ON finance_stockreceipt
            WHEN {delta} > 0 BEGIN
                INSERT INTO finance_partitem(receipt_id,status,warehouse_issue_id,created_at)
                SELECT NEW.id,'in_stock',NULL,CURRENT_TIMESTAMP
                FROM {digits} a CROSS JOIN {digits} b CROSS JOIN {digits} c
                WHERE a.n*100+b.n*10+c.n < {delta};
            END
        """)
    cursor.execute("""
        CREATE TRIGGER ti_item_no_delete BEFORE DELETE ON finance_partitem
        BEGIN SELECT RAISE(ABORT,'PartItem deletion is forbidden'); END
    """)
    cursor.execute("""
        CREATE TRIGGER ti_item_no_reparent BEFORE UPDATE OF receipt_id ON finance_partitem
        WHEN NEW.receipt_id IS NOT OLD.receipt_id
        BEGIN SELECT RAISE(ABORT,'PartItem receipt is immutable'); END
    """)
    cursor.execute("""
        CREATE TRIGGER ti_item_no_extra BEFORE INSERT ON finance_partitem
        WHEN (SELECT COUNT(*) FROM finance_partitem WHERE receipt_id=NEW.receipt_id) >=
             (SELECT quantity FROM finance_stockreceipt WHERE id=NEW.receipt_id)
        BEGIN SELECT RAISE(ABORT,'PartItem count exceeds receipt quantity'); END
    """)


def install_stock_integrity(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor not in ("postgresql", "sqlite"):
        raise RuntimeError("DB-level tenant integrity requires PostgreSQL or SQLite")
    with connection.cursor() as cursor:
        if connection.vendor == "postgresql":
            tables = sorted(set(ROOTS) | {x[0] for x in EDGES} | {"crm_crmdevice", "finance_partitem"})
            for table in tables:
                cursor.execute(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE")
        # SQLite's first schema write below serializes other writers; then
        # preflight runs before the migration transaction commits.
        if connection.vendor == "sqlite":
            cursor.execute("CREATE TABLE ti_migration_lock (id integer)")
        _preflight(cursor, connection.vendor == "postgresql")
        if connection.vendor == "postgresql":
            _postgres(cursor)
        else:
            _sqlite(cursor)
            cursor.execute("DROP TABLE ti_migration_lock")


def create_payment_guard(apps, schema_editor):
    table = "crm_crmcustomerpayment"
    with schema_editor.connection.cursor() as cursor:
        if schema_editor.connection.vendor == "postgresql":
            cursor.execute(f"""
                CREATE FUNCTION crm_customer_payment_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
                BEGIN
                    IF TG_OP = 'DELETE' OR TG_OP = 'UPDATE' THEN
                        RAISE EXCEPTION 'customer payments are immutable' USING ERRCODE = '23514';
                    END IF;
                    IF NEW.organization_id IS DISTINCT FROM
                        (SELECT organization_id FROM crm_crmorder WHERE id=NEW.order_id FOR SHARE) THEN
                        RAISE EXCEPTION 'customer payment tenant mismatch' USING ERRCODE = '23514';
                    END IF;
                    RETURN NEW;
                END $fn$;
                CREATE TRIGGER crm_customer_payment_guard_trigger
                BEFORE INSERT OR UPDATE OR DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION crm_customer_payment_guard();
            """)
        elif schema_editor.connection.vendor == "sqlite":
            cursor.execute(f"""
                CREATE TRIGGER crm_customer_payment_insert_guard BEFORE INSERT ON {table}
                FOR EACH ROW WHEN NEW.organization_id IS NOT
                    (SELECT organization_id FROM crm_crmorder WHERE id=NEW.order_id)
                BEGIN SELECT RAISE(ABORT, 'customer payment tenant mismatch'); END;
            """)
            cursor.execute(f"""
                CREATE TRIGGER crm_customer_payment_update_guard BEFORE UPDATE ON {table}
                BEGIN SELECT RAISE(ABORT, 'customer payments are immutable'); END;
            """)
            cursor.execute(f"""
                CREATE TRIGGER crm_customer_payment_delete_guard BEFORE DELETE ON {table}
                BEGIN SELECT RAISE(ABORT, 'customer payments are immutable'); END;
            """)
        else:
            raise RuntimeError("Customer payments require PostgreSQL or SQLite tenant guards")


def drop_payment_guard(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        if schema_editor.connection.vendor == "postgresql":
            cursor.execute("DROP TRIGGER IF EXISTS crm_customer_payment_guard_trigger ON crm_crmcustomerpayment")
            cursor.execute("DROP FUNCTION IF EXISTS crm_customer_payment_guard()")
        elif schema_editor.connection.vendor == "sqlite":
            for name in ("insert", "update", "delete"):
                cursor.execute(f"DROP TRIGGER IF EXISTS crm_customer_payment_{name}_guard")



def create_payroll_guard(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        if schema_editor.connection.vendor == "postgresql":
            cursor.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
            cursor.execute("""
                ALTER TABLE finance_payrollperiod
                ADD CONSTRAINT exclude_tenant_payroll_period_overlap
                EXCLUDE USING gist (organization_id WITH =, daterange(start_date, end_date, '[]') WITH &&)
                WHERE (organization_id IS NOT NULL)
            """)
        else:
            for operation in ("INSERT", "UPDATE"):
                cursor.execute(f"""
                    CREATE TRIGGER finance_period_overlap_{operation.lower()}
                    BEFORE {operation} ON finance_payrollperiod
                    WHEN NEW.organization_id IS NOT NULL AND EXISTS (
                        SELECT 1 FROM finance_payrollperiod existing
                        WHERE existing.organization_id = NEW.organization_id
                          AND existing.id IS NOT NEW.id
                          AND existing.start_date <= NEW.end_date
                          AND existing.end_date >= NEW.start_date
                    )
                    BEGIN SELECT RAISE(ABORT, 'tenant payroll period overlaps'); END
                """)


def drop_payroll_guard(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        if schema_editor.connection.vendor == "postgresql":
            cursor.execute("""
                ALTER TABLE finance_payrollperiod
                DROP CONSTRAINT IF EXISTS exclude_tenant_payroll_period_overlap
            """)
        else:
            for operation in ("insert", "update"):
                cursor.execute(f"DROP TRIGGER IF EXISTS finance_period_overlap_{operation}")


def drop_stock_integrity(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        if schema_editor.connection.vendor == "postgresql":
            names = [(table, f"ti_{table}") for table in ROOTS]
            names.extend((table, f"ti_links_{table}") for table, _, _ in EDGES)
            names.extend((
                ("crm_crmdevice", "ti_device"),
                ("crm_crmorder", "ti_order_device"),
                ("finance_stockreceipt", "ti_receipt_guard"),
                ("finance_stockreceipt", "ti_receipt_generate"),
                ("finance_partitem", "ti_item_guard"),
            ))
            for table, name in names:
                cursor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
                cursor.execute(f"DROP FUNCTION IF EXISTS {name}()")
        else:
            names = [f"ti_{table}" for table in ROOTS]
            names.extend(f"ti_links_{table}_{op}" for table, _, _ in EDGES for op in ("insert", "update"))
            names.extend((
                "ti_device", "ti_order_device_insert", "ti_order_device_update",
                "ti_receipt_guard_insert", "ti_receipt_guard_update",
                "ti_receipt_generate_insert", "ti_receipt_generate_update",
                "ti_item_no_delete", "ti_item_no_reparent", "ti_item_no_extra",
            ))
            for name in names:
                cursor.execute(f"DROP TRIGGER IF EXISTS {name}")


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0005_repair_work_guards"), ("finance", "0016_distributedexpense_organization_and_more"), ("crm", "0014_crmbrand_organization_crmclient_organization_and_more")]
    operations = [
        migrations.RunPython(install_stock_integrity, drop_stock_integrity),
        migrations.RunPython(create_payment_guard, drop_payment_guard),
        migrations.RunPython(create_payroll_guard, drop_payroll_guard),
    ]
