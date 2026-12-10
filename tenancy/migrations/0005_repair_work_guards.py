"""Install work and workflow guards for the now-mounted original repair APIs.

The model schema is already present in the target's initial migrations. Keep
PostgreSQL's source-native order locking and repair projection guards. SQLite
supports the ordinary task and workflow editor; the source's experimental
financial projection remains PostgreSQL-only.
"""

from django.db import migrations


POSTGRES_GUARDS = (
    # Tehsfera tenancy 0033.
    (
        """
        CREATE FUNCTION tenancy_workflow_creation_tenant_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.kind = 'status' AND NOT EXISTS (
            SELECT 1 FROM tenancy_organizationrepairstatus
            WHERE id = NEW.status_id AND organization_id = NEW.organization_id
          ) THEN
            RAISE EXCEPTION 'status creation result belongs to another organization' USING ERRCODE = '23514';
          END IF;
          IF NEW.kind = 'transition' AND NOT EXISTS (
            SELECT 1 FROM tenancy_organizationrepairtransition
            WHERE id = NEW.transition_id AND organization_id = NEW.organization_id
          ) THEN
            RAISE EXCEPTION 'transition creation result belongs to another organization' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_workflow_creation_tenant_guard_trg
          BEFORE INSERT OR UPDATE OF organization_id, kind, status_id, transition_id
          ON tenancy_repairworkflowcreationoperation
          FOR EACH ROW EXECUTE FUNCTION tenancy_workflow_creation_tenant_guard();
        """,
        """
        DROP TRIGGER tenancy_workflow_creation_tenant_guard_trg ON tenancy_repairworkflowcreationoperation;
        DROP FUNCTION tenancy_workflow_creation_tenant_guard();
        """,
    ),
    # Tehsfera tenancy 0034 and the final 0038 work-log guard.
    (
        """
        CREATE FUNCTION tenancy_repair_work_log_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'repair work log is immutable' USING ERRCODE = '23514'; END IF;
          IF NOT EXISTS (SELECT 1 FROM crm_crmorder WHERE id = NEW.order_id AND organization_id = NEW.organization_id) THEN
            RAISE EXCEPTION 'repair work log order belongs to another organization' USING ERRCODE = '23514';
          END IF;
          IF NEW.task_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tenancy_repairtask t WHERE t.id = NEW.task_id
              AND t.order_id = NEW.order_id AND t.organization_id = NEW.organization_id
          ) THEN RAISE EXCEPTION 'repair work log task belongs to another order' USING ERRCODE = '23514'; END IF;
          IF NEW.price_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM crm_crmworkitem w WHERE w.id = NEW.price_item_id AND w.order_id = NEW.order_id
          ) THEN RAISE EXCEPTION 'repair work log priced item belongs to another order' USING ERRCODE = '23514'; END IF;
          IF NEW.task_id IS NOT NULL AND NEW.price_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tenancy_repairtask t WHERE t.id = NEW.task_id AND t.price_item_id = NEW.price_item_id
          ) THEN RAISE EXCEPTION 'repair work log task and priced item differ' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_repair_work_log_guard_trg
          BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairworklog
          FOR EACH ROW EXECUTE FUNCTION tenancy_repair_work_log_guard();
        """,
        """
        DROP TRIGGER tenancy_repair_work_log_guard_trg ON tenancy_repairworklog;
        DROP FUNCTION tenancy_repair_work_log_guard();
        """,
    ),
    # Tehsfera tenancy 0035.
    (
        """
        CREATE FUNCTION tenancy_repair_task_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE order_row crm_crmorder%ROWTYPE;
        BEGIN
          IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'repair task cannot be deleted' USING ERRCODE = '23514'; END IF;
          IF TG_OP = 'UPDATE' THEN
            IF NEW.organization_id IS DISTINCT FROM OLD.organization_id
              OR NEW.order_id IS DISTINCT FROM OLD.order_id
              OR NEW.price_item_id IS DISTINCT FROM OLD.price_item_id
              OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id THEN
              RAISE EXCEPTION 'repair task identity and priced line cannot be changed' USING ERRCODE = '23514';
            END IF;
            IF OLD.state IN ('done', 'canceled') AND (
              NEW.state IS DISTINCT FROM OLD.state
              OR NEW.executor_id IS DISTINCT FROM OLD.executor_id
              OR NEW.title IS DISTINCT FROM OLD.title
              OR NEW.plan_description IS DISTINCT FROM OLD.plan_description
              OR NEW.is_required IS DISTINCT FROM OLD.is_required
              OR NEW.started_at IS DISTINCT FROM OLD.started_at
              OR NEW.completed_at IS DISTINCT FROM OLD.completed_at
            ) THEN
              RAISE EXCEPTION 'completed or canceled repair task is immutable' USING ERRCODE = '23514';
            END IF;
          END IF;
          SELECT * INTO order_row FROM crm_crmorder WHERE id = NEW.order_id FOR UPDATE;
          IF NOT FOUND OR order_row.organization_id IS DISTINCT FROM NEW.organization_id
            OR order_row.work_policy_version <> 2 THEN
            RAISE EXCEPTION 'repair task must belong to a version 2 tenant order' USING ERRCODE = '23514';
          END IF;
          IF order_row.status IN ('issued', 'canceled') THEN
            RAISE EXCEPTION 'terminal repair order cannot change tasks' USING ERRCODE = '23514';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM tenancy_organization
                         WHERE id = NEW.organization_id AND business_type = 'DEVICE_REPAIR') THEN
            RAISE EXCEPTION 'repair task requires DEVICE_REPAIR organization' USING ERRCODE = '23514';
          END IF;
          IF NEW.executor_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM finance_employee WHERE id = NEW.executor_id AND organization_id = NEW.organization_id
          ) THEN RAISE EXCEPTION 'task executor belongs to another organization' USING ERRCODE = '23514'; END IF;
          IF NEW.price_item_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM crm_crmworkitem WHERE id = NEW.price_item_id AND order_id = NEW.order_id
          ) THEN RAISE EXCEPTION 'priced work belongs to another order' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_repair_task_guard_trg
          BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairtask
          FOR EACH ROW EXECUTE FUNCTION tenancy_repair_task_guard();

        CREATE FUNCTION tenancy_repair_task_event_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'repair task event is immutable' USING ERRCODE = '23514'; END IF;
          IF NOT EXISTS (
            SELECT 1 FROM tenancy_repairtask t
            WHERE t.id = NEW.task_id AND t.order_id = NEW.order_id AND t.organization_id = NEW.organization_id
          ) THEN RAISE EXCEPTION 'repair task event belongs to another order or organization' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_repair_task_event_guard_trg
          BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairtaskevent
          FOR EACH ROW EXECUTE FUNCTION tenancy_repair_task_event_guard();

        CREATE FUNCTION tenancy_repair_task_part_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'repair task part link is immutable' USING ERRCODE = '23514'; END IF;
          IF NOT EXISTS (
            SELECT 1 FROM tenancy_repairtask t
            JOIN crm_crmorder o ON o.id = t.order_id
            JOIN crm_crmorderpartusage u ON u.id = NEW.part_usage_id
            WHERE t.id = NEW.task_id AND u.order_id = t.order_id AND u.status = 'installed'
              AND o.status NOT IN ('issued', 'canceled')
          ) THEN RAISE EXCEPTION 'part installation belongs to another or closed repair' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_repair_task_part_guard_trg
          BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairtaskpartlink
          FOR EACH ROW EXECUTE FUNCTION tenancy_repair_task_part_guard();
        """,
        """
        DROP TRIGGER tenancy_repair_task_part_guard_trg ON tenancy_repairtaskpartlink;
        DROP FUNCTION tenancy_repair_task_part_guard();
        DROP TRIGGER tenancy_repair_task_event_guard_trg ON tenancy_repairtaskevent;
        DROP FUNCTION tenancy_repair_task_event_guard();
        DROP TRIGGER tenancy_repair_task_guard_trg ON tenancy_repairtask;
        DROP FUNCTION tenancy_repair_task_guard();
        """,
    ),
    # Tehsfera tenancy 0036.
    (
        """
        CREATE FUNCTION tenancy_repair_work_agreement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE current_price numeric;
        BEGIN
          IF TG_OP <> 'INSERT' THEN
            RAISE EXCEPTION 'approved repair work agreement is immutable' USING ERRCODE = '23514';
          END IF;
          SELECT agreed_price INTO current_price FROM crm_crmorder
            WHERE id = NEW.order_id AND organization_id = NEW.organization_id
              AND work_policy_version = 2 AND status NOT IN ('ready', 'issued', 'canceled')
            FOR UPDATE;
          IF NOT FOUND OR current_price IS DISTINCT FROM NEW.amount THEN
            RAISE EXCEPTION 'agreement must match the current tenant repair price' USING ERRCODE = '23514';
          END IF;
          IF jsonb_typeof(NEW.scope) <> 'array' OR length(NEW.scope_hash) <> 64
             OR length(NEW.request_digest) <> 64 THEN
            RAISE EXCEPTION 'invalid repair work agreement snapshot' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_repair_work_agreement_guard_trg
          BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairworkagreement
          FOR EACH ROW EXECUTE FUNCTION tenancy_repair_work_agreement_guard();

        CREATE FUNCTION tenancy_repair_task_result_kind_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.state IN ('done', 'canceled') AND NEW.result_kind IS DISTINCT FROM OLD.result_kind THEN
            RAISE EXCEPTION 'completed task result kind is immutable' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER tenancy_repair_task_result_kind_guard_trg
          BEFORE UPDATE OF result_kind ON tenancy_repairtask
          FOR EACH ROW EXECUTE FUNCTION tenancy_repair_task_result_kind_guard();
        """,
        """
        DROP TRIGGER tenancy_repair_task_result_kind_guard_trg ON tenancy_repairtask;
        DROP FUNCTION tenancy_repair_task_result_kind_guard();
        DROP TRIGGER tenancy_repair_work_agreement_guard_trg ON tenancy_repairworkagreement;
        DROP FUNCTION tenancy_repair_work_agreement_guard();
        """,
    ),
    # Tehsfera tenancy 0039.
    (
        """
        CREATE FUNCTION experimental_repair_tenant_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME = 'tenancy_experimentalrepairworkspace' THEN
            IF NOT EXISTS (SELECT 1 FROM crm_crmorder o WHERE o.id=NEW.order_id AND o.organization_id=NEW.organization_id) THEN
              RAISE EXCEPTION 'repair order tenant mismatch' USING ERRCODE = '23514'; END IF;
          ELSIF TG_TABLE_NAME = 'tenancy_repairwork' THEN
            IF NOT EXISTS (SELECT 1 FROM tenancy_experimentalrepairworkspace w WHERE w.id=NEW.workspace_id AND w.organization_id=NEW.organization_id) THEN
              RAISE EXCEPTION 'repair work tenant mismatch' USING ERRCODE = '23514'; END IF;
            IF NEW.executor_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM finance_employee e WHERE e.id=NEW.executor_id AND e.organization_id=NEW.organization_id) THEN
              RAISE EXCEPTION 'repair work executor tenant mismatch' USING ERRCODE = '23514'; END IF;
          ELSE
            IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'repair work changes are immutable' USING ERRCODE = '23514'; END IF;
            IF NOT EXISTS (SELECT 1 FROM tenancy_repairwork w WHERE w.id=NEW.work_id AND w.organization_id=NEW.organization_id) THEN
              RAISE EXCEPTION 'repair work change tenant mismatch' USING ERRCODE = '23514'; END IF;
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER experimental_repair_workspace_guard BEFORE INSERT OR UPDATE ON tenancy_experimentalrepairworkspace FOR EACH ROW EXECUTE FUNCTION experimental_repair_tenant_guard();
        CREATE TRIGGER experimental_repair_work_guard BEFORE INSERT OR UPDATE ON tenancy_repairwork FOR EACH ROW EXECUTE FUNCTION experimental_repair_tenant_guard();
        CREATE TRIGGER experimental_repair_change_guard BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairworkchange FOR EACH ROW EXECUTE FUNCTION experimental_repair_tenant_guard();
        """,
        """
        DROP TRIGGER experimental_repair_change_guard ON tenancy_repairworkchange;
        DROP TRIGGER experimental_repair_work_guard ON tenancy_repairwork;
        DROP TRIGGER experimental_repair_workspace_guard ON tenancy_experimentalrepairworkspace;
        DROP FUNCTION experimental_repair_tenant_guard();
        """,
    ),
    # Tehsfera tenancy 0040.
    (
        """
        CREATE FUNCTION repair_projection_write_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE old_order bigint; new_order bigint;
        BEGIN
          IF TG_OP <> 'INSERT' THEN old_order := OLD.order_id; END IF;
          IF TG_OP <> 'DELETE' THEN new_order := NEW.order_id; END IF;
          IF EXISTS (SELECT 1 FROM tenancy_experimentalrepairworkspace w WHERE w.order_id IN (old_order, new_order))
             AND COALESCE(current_setting('tehsfera.repair_projection', true), '') <> 'allow' THEN
            RAISE EXCEPTION 'projected repair works must be changed through the new repair service' USING ERRCODE = '23514';
          END IF;
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER repair_projection_write_guard BEFORE INSERT OR UPDATE OR DELETE ON crm_crmworkitem
          FOR EACH ROW EXECUTE FUNCTION repair_projection_write_guard();
        CREATE FUNCTION repair_projection_consistency_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.state = 'void' AND NEW.projection_id IS NOT NULL THEN
            RAISE EXCEPTION 'void repair work cannot have a financial projection' USING ERRCODE = '23514';
          END IF;
          IF NEW.state = 'active' AND NOT EXISTS (
            SELECT 1 FROM crm_crmworkitem p JOIN tenancy_experimentalrepairworkspace w ON w.id=NEW.workspace_id
            WHERE p.id=NEW.projection_id AND p.order_id=w.order_id AND w.organization_id=NEW.organization_id
              AND p.name=NEW.name AND p.quantity=NEW.quantity AND p.unit_price=NEW.unit_price AND p.comment=NEW.result
          ) THEN RAISE EXCEPTION 'repair work and projection must match' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER repair_projection_consistency_guard BEFORE INSERT OR UPDATE ON tenancy_repairwork
          FOR EACH ROW EXECUTE FUNCTION repair_projection_consistency_guard();
        """,
        """
        DROP TRIGGER repair_projection_consistency_guard ON tenancy_repairwork;
        DROP FUNCTION repair_projection_consistency_guard();
        DROP TRIGGER repair_projection_write_guard ON crm_crmworkitem;
        DROP FUNCTION repair_projection_write_guard();
        """,
    ),
    # Tehsfera tenancy 0041.
    (
        """
        CREATE FUNCTION repair_completion_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'repair completion operations are immutable' USING ERRCODE = '23514'; END IF;
          IF NOT EXISTS (SELECT 1 FROM tenancy_experimentalrepairworkspace w WHERE w.id=NEW.workspace_id AND w.organization_id=NEW.organization_id) THEN
            RAISE EXCEPTION 'repair completion tenant mismatch' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER repair_completion_guard BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repaircompletionoperation
          FOR EACH ROW EXECUTE FUNCTION repair_completion_guard();
        """,
        """
        DROP TRIGGER repair_completion_guard ON tenancy_repaircompletionoperation; DROP FUNCTION repair_completion_guard();
        """,
    ),
    # Tehsfera tenancy 0042.
    (
        """
        CREATE FUNCTION repair_advance_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'repair advance operations are immutable' USING ERRCODE = '23514'; END IF;
          IF NOT EXISTS (SELECT 1 FROM tenancy_experimentalrepairworkspace w JOIN crm_crmcustomerpayment p ON p.order_id=w.order_id
            WHERE w.id=NEW.workspace_id AND w.organization_id=NEW.organization_id
              AND p.id=NEW.payment_id AND p.organization_id=NEW.organization_id AND p.created_by_id=NEW.author_id) THEN
            RAISE EXCEPTION 'repair advance tenant or payment mismatch' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER repair_advance_guard BEFORE INSERT OR UPDATE OR DELETE ON tenancy_repairadvanceoperation
          FOR EACH ROW EXECUTE FUNCTION repair_advance_guard();
        """,
        """
        DROP TRIGGER repair_advance_guard ON tenancy_repairadvanceoperation; DROP FUNCTION repair_advance_guard();
        """,
    ),
)


WORKFLOW_SCOPE = """
    (NEW.kind = 'status' AND NOT EXISTS (
        SELECT 1 FROM tenancy_organizationrepairstatus WHERE id = NEW.status_id AND organization_id = NEW.organization_id
    )) OR (NEW.kind = 'transition' AND NOT EXISTS (
        SELECT 1 FROM tenancy_organizationrepairtransition WHERE id = NEW.transition_id AND organization_id = NEW.organization_id
    ))
"""
WORK_LOG_SCOPE = """
    NOT EXISTS (SELECT 1 FROM crm_crmorder WHERE id = NEW.order_id AND organization_id = NEW.organization_id)
    OR (NEW.task_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM tenancy_repairtask WHERE id = NEW.task_id AND order_id = NEW.order_id
            AND organization_id = NEW.organization_id AND (NEW.price_item_id IS NULL OR price_item_id = NEW.price_item_id)
    )) OR (NEW.price_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM crm_crmworkitem WHERE id = NEW.price_item_id AND order_id = NEW.order_id
    ))
"""
TASK_SCOPE = """
    NOT EXISTS (
        SELECT 1 FROM crm_crmorder o JOIN tenancy_organization tenant ON tenant.id = o.organization_id
        WHERE o.id = NEW.order_id AND o.organization_id = NEW.organization_id AND o.work_policy_version = 2
            AND o.status NOT IN ('issued', 'canceled') AND tenant.business_type = 'DEVICE_REPAIR'
    ) OR (NEW.executor_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM finance_employee WHERE id = NEW.executor_id AND organization_id = NEW.organization_id
    )) OR (NEW.price_item_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM crm_crmworkitem WHERE id = NEW.price_item_id AND order_id = NEW.order_id
    ))
"""
TASK_IDENTITY = ("organization_id", "order_id", "price_item_id", "created_by_id")
CLOSED_TASK_FIELDS = ("state", "executor_id", "title", "plan_description", "is_required", "started_at", "completed_at", "result_kind")
TASK_EVENT_SCOPE = """
    NOT EXISTS (SELECT 1 FROM tenancy_repairtask WHERE id = NEW.task_id AND order_id = NEW.order_id
        AND organization_id = NEW.organization_id)
"""
TASK_PART_SCOPE = """
    NOT EXISTS (
        SELECT 1 FROM tenancy_repairtask t JOIN crm_crmorder o ON o.id = t.order_id
        JOIN crm_crmorderpartusage u ON u.id = NEW.part_usage_id
        WHERE t.id = NEW.task_id AND u.order_id = t.order_id AND u.status = 'installed'
            AND o.status NOT IN ('issued', 'canceled')
    )
"""
AGREEMENT_SCOPE = """
    NOT EXISTS (SELECT 1 FROM crm_crmorder WHERE id = NEW.order_id AND organization_id = NEW.organization_id
        AND work_policy_version = 2 AND status NOT IN ('ready', 'issued', 'canceled') AND agreed_price = NEW.amount)
    OR json_type(NEW.scope) IS NOT 'array' OR length(NEW.scope_hash) <> 64 OR length(NEW.request_digest) <> 64
"""


def changed(fields):
    return " OR ".join(f"NEW.{field} IS NOT OLD.{field}" for field in fields)


SQLITE_GUARDS = (
    ("workflow_scope", "tenancy_repairworkflowcreationoperation", ("INSERT", "UPDATE"), WORKFLOW_SCOPE),
    ("work_log_scope", "tenancy_repairworklog", ("INSERT",), WORK_LOG_SCOPE),
    ("work_log_immutable", "tenancy_repairworklog", ("UPDATE", "DELETE"), "1"),
    ("task_scope", "tenancy_repairtask", ("INSERT", "UPDATE"), TASK_SCOPE),
    ("task_identity", "tenancy_repairtask", ("UPDATE",), changed(TASK_IDENTITY)),
    ("task_closed", "tenancy_repairtask", ("UPDATE",), f"OLD.state IN ('done', 'canceled') AND ({changed(CLOSED_TASK_FIELDS)})"),
    ("task_delete", "tenancy_repairtask", ("DELETE",), "1"),
    ("task_event_scope", "tenancy_repairtaskevent", ("INSERT",), TASK_EVENT_SCOPE),
    ("task_event_immutable", "tenancy_repairtaskevent", ("UPDATE", "DELETE"), "1"),
    ("task_part_scope", "tenancy_repairtaskpartlink", ("INSERT",), TASK_PART_SCOPE),
    ("task_part_immutable", "tenancy_repairtaskpartlink", ("UPDATE", "DELETE"), "1"),
    ("task_agreement_scope", "tenancy_repairworkagreement", ("INSERT",), AGREEMENT_SCOPE),
    ("task_agreement_immutable", "tenancy_repairworkagreement", ("UPDATE", "DELETE"), "1"),
)


def install(apps, schema_editor):
    vendor = schema_editor.connection.vendor
    with schema_editor.connection.cursor() as cursor:
        if vendor == "postgresql":
            for forward, _ in POSTGRES_GUARDS:
                cursor.execute(forward)
        elif vendor == "sqlite":
            for name, table, actions, condition in SQLITE_GUARDS:
                for action in actions:
                    cursor.execute(f"""
                        CREATE TRIGGER crm_{name}_{action.lower()} BEFORE {action} ON {table}
                        WHEN {condition}
                        BEGIN SELECT RAISE(ABORT, 'invalid repair work relation or state'); END
                    """)


def uninstall(apps, schema_editor):
    vendor = schema_editor.connection.vendor
    with schema_editor.connection.cursor() as cursor:
        if vendor == "postgresql":
            for _, backward in reversed(POSTGRES_GUARDS):
                cursor.execute(backward)
        elif vendor == "sqlite":
            for name, _, actions, _ in SQLITE_GUARDS:
                for action in actions:
                    cursor.execute(f"DROP TRIGGER IF EXISTS crm_{name}_{action.lower()}")


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0003_receipt_correction_guard")]
    operations = [migrations.RunPython(install, uninstall)]
