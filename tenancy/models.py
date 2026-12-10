import uuid
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .db_expressions import RepairStatusICULower


def organization_logo_path(instance, filename):
    extension = Path(filename).suffix.lower()
    if extension not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        extension = ".png"
    return f"organization_logos/{instance.public_id}/{uuid.uuid4().hex}{extension}"


class Organization(models.Model):
    class BusinessType(models.TextChoices):
        DEVICE_REPAIR = "DEVICE_REPAIR", "Ремонт техники"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=160)
    city = models.CharField(max_length=120, blank=True)
    time_zone = models.CharField(max_length=64, default="Europe/Minsk")
    contact_phone = models.CharField(max_length=40, blank=True)
    address = models.CharField(max_length=255, blank=True)
    logo = models.ImageField("Логотип", upload_to=organization_logo_path, blank=True)
    business_type = models.CharField(
        "Направление бизнеса", max_length=20,
        choices=BusinessType.choices, default=BusinessType.DEVICE_REPAIR,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class RepairWorkPolicy(models.Model):
    """Opt-in for future DEVICE_REPAIR orders; absent row means legacy policy."""

    organization = models.OneToOneField(Organization, on_delete=models.PROTECT, primary_key=True)
    enabled = models.BooleanField(default=False)


class OrganizationCreationRequest(models.Model):
    """Stable result for a repeated onboarding POST."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    key = models.UUIDField()
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="uniq_org_creation_request")]


class StockReceiptSubmission(models.Model):
    """One receipt for one submitted form token, including repeated POSTs."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    key = models.UUIDField()
    receipt = models.OneToOneField("finance.StockReceipt", on_delete=models.PROTECT)
    # Historical submissions predate payload hashing; their original request is unknowable.
    request_hash = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "key"], name="uniq_tenant_receipt_submission")]


class StockReceiptCorrection(models.Model):
    """Immutable replacement of an untouched stock receipt; both batches stay auditable."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    original_receipt = models.OneToOneField(
        "finance.StockReceipt", on_delete=models.PROTECT, related_name="replacement_correction",
    )
    replacement_receipt = models.OneToOneField(
        "finance.StockReceipt", on_delete=models.PROTECT, related_name="source_correction",
    )
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_hash = models.CharField(max_length=64)
    original_part_name = models.CharField(max_length=160)
    original_supplier_name = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "operation_key"], name="uniq_receipt_correction_operation"),
            models.CheckConstraint(condition=~Q(original_receipt=F("replacement_receipt")), name="receipt_correction_distinct_batches"),
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if self.original_receipt_id and self.original_receipt.organization_id != self.organization_id:
            raise ValidationError({"original_receipt": "Поступление относится к другой организации."})
        if self.replacement_receipt_id and self.replacement_receipt.organization_id != self.organization_id:
            raise ValidationError({"replacement_receipt": "Поступление относится к другой организации."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class OrganizationMember(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Владелец"
        ADMIN = "admin", "Администратор"
        MASTER = "master", "Мастер"

    class Status(models.TextChoices):
        INVITED = "invited", "Приглашён"
        PENDING = "pending", "Ожидает одобрения"
        APPROVED = "approved", "Одобрен"
        REJECTED = "rejected", "Отклонён"
        SUSPENDED = "suspended", "Приостановлен"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="organization_memberships")
    employee = models.OneToOneField(
        "finance.Employee", on_delete=models.PROTECT, null=True, blank=True,
        related_name="tenant_membership",
    )
    role = models.CharField(max_length=12, choices=Role.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    had_approved_access = models.BooleanField(default=False)
    must_change_password = models.BooleanField(
        default=False,
        help_text="Требовать смену временного пароля при следующем входе.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "user"], name="uniq_organization_member_user")]
        indexes = [models.Index(fields=["organization", "status", "role"])]


class FinancialPermissionGrant(models.Model):
    class Code(models.TextChoices):
        VIEW_FINANCE = "view_finance", "Просмотр финансов и прибыли"
        MANAGE_INCOME_EXPENSE = "manage_income_expense", "Управление доходами и расходами"
        VIEW_ALL_PAYROLL = "view_all_payroll", "Просмотр всех зарплат"
        MANAGE_PAYROLL = "manage_payroll", "Начисления и выплаты"
        MANAGE_PURCHASING = "manage_purchasing", "Закупки и поставщики"
        MANAGE_SERVICE_CATALOG = "manage_service_catalog", "Каталог услуг"
        MANAGE_AGREED_PRICE = "manage_agreed_price", "Согласованная стоимость ремонта"
        ACCEPT_CUSTOMER_PAYMENT = "accept_customer_payment", "Приём оплаты ремонта"
        VIEW_PAYMENT_HISTORY = "view_payment_history", "История оплат ремонта"
        ISSUE_REPAIR = "issue_repair", "Выдача ремонта клиенту"
        MANAGE_WORKSHOP_SETTINGS = "manage_workshop_settings", "Управление настройками мастерской"
        MANAGE_REPAIRS = "manage_repairs", "Работа с ремонтами и кодами устройств"

    member = models.ForeignKey(OrganizationMember, on_delete=models.PROTECT, related_name="financial_grants")
    code = models.CharField(max_length=32, choices=Code.choices)
    is_active = models.BooleanField(default=True)
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="financial_grants_given")
    granted_at = models.DateTimeField(default=timezone.now)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="financial_grants_revoked")
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "code"], name="uniq_member_financial_permission")]


class FinancialPermissionAudit(models.Model):
    class Action(models.TextChoices):
        GRANTED = "granted", "Выдано"
        REVOKED = "revoked", "Отозвано"

    grant = models.ForeignKey(FinancialPermissionGrant, on_delete=models.PROTECT, related_name="audit_entries")
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=10, choices=Action.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["organization", "created_at"])]


class SupportAccessGrant(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="support_grants")
    authorized_by = models.ForeignKey(OrganizationMember, on_delete=models.PROTECT, related_name="support_grants_authorized")
    support_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="support_access_grants")
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="support_grants_revoked")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(expires_at__gt=F("starts_at")), name="support_grant_valid_interval")]
        indexes = [models.Index(fields=["organization", "support_user", "expires_at"])]

    def is_effective(self, at=None):
        at = at or timezone.now()
        if not (self.starts_at <= at < self.expires_at and self.revoked_at is None):
            return False
        return bool(
            Organization.objects.filter(pk=self.organization_id, is_active=True).exists()
            and get_user_model().objects.filter(pk=self.support_user_id, is_active=True).exists()
            and OrganizationMember.objects.filter(
                pk=self.authorized_by_id,
                organization_id=self.organization_id,
                role=OrganizationMember.Role.OWNER,
                status=OrganizationMember.Status.APPROVED,
            ).exists()
        )


class SupportAccessAudit(models.Model):
    class Action(models.TextChoices):
        GRANTED = "granted", "Разрешено"
        REVOKED = "revoked", "Отозвано"
        USED = "used", "Действие поддержки"

    grant = models.ForeignKey(SupportAccessGrant, on_delete=models.PROTECT, related_name="audit_entries")
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=10, choices=Action.choices)
    description = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["organization", "created_at"])]


class TenantDeviceCode(models.Model):
    """Encrypted per-repair credential; never use legacy CRMDevice.unlock_code."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    order = models.OneToOneField("crm.CRMOrder", on_delete=models.PROTECT, related_name="tenant_device_code")
    ciphertext = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "order"], name="uniq_tenant_device_code_order")]


class DeviceCodeKeyState(models.Model):
    """Installation-wide key fingerprint, never the encryption key itself."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    key_digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)


class RepairClientCreationOperation(models.Model):
    """Durable result of one React client-create request, scoped to a workshop."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    client = models.ForeignKey("crm.CRMClient", on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"], name="uniq_repair_client_create_operation",
        )]


class RepairServiceCreationOperation(models.Model):
    """Durable result of one React service-create request, scoped to a workshop."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    service = models.ForeignKey("crm.CRMWorkTemplate", on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"], name="uniq_repair_service_create_operation",
        )]


class RepairSupplierCreationOperation(models.Model):
    """Durable result of one React supplier-create request in a workshop."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    supplier = models.ForeignKey("finance.Supplier", on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"], name="uniq_repair_supplier_create_operation",
        )]


class RepairSupplierPaymentOperation(models.Model):
    """Durable result of one React supplier payment in a workshop."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    payment = models.ForeignKey("finance.SupplierPayment", on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"], name="uniq_repair_supplier_payment_operation",
        )]


class SupplierPaymentCorrection(models.Model):
    """Immutable accounting correction of a supplier payment."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    payment = models.ForeignKey(
        "finance.SupplierPayment", on_delete=models.PROTECT, related_name="corrections",
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    effective_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField()
    signed_delta = models.DecimalField(max_digits=12, decimal_places=2)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)

    class Meta:
        ordering = ["effective_date", "created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "operation_key"],
                name="uniq_supplier_payment_correction_operation",
            ),
            models.CheckConstraint(
                condition=~Q(signed_delta=0),
                name="supplier_payment_correction_nonzero",
            ),
        ]


class RepairSupplierReturnOperation(models.Model):
    """Original physical return request and its immutable tenant result."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    supplier_return = models.OneToOneField("finance.SupplierReturn", on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"], name="uniq_repair_supplier_return_operation",
        )]


class RepairFinanceEntryOperation(models.Model):
    """One durable React expense or other-income create request."""

    class Kind(models.TextChoices):
        EXPENSE = "expense", "Расход"
        INCOME = "income", "Дополнительный доход"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    kind = models.CharField(max_length=7, choices=Kind.choices)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    expense = models.OneToOneField("finance.Expense", null=True, blank=True, on_delete=models.PROTECT)
    income = models.OneToOneField("finance.OtherIncome", null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "kind", "operation_key"], name="uniq_repair_finance_entry_operation"),
            models.CheckConstraint(condition=(
                Q(kind="expense", expense__isnull=False, income__isnull=True)
                | Q(kind="income", expense__isnull=True, income__isnull=False)
            ), name="repair_finance_entry_result_matches_kind"),
        ]


class RepairPayrollPeriodCreationOperation(models.Model):
    """One durable tenant payroll-period creation request."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    period = models.ForeignKey("finance.PayrollPeriod", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"],
            name="uniq_repair_payroll_period_creation_operation",
        )]


class RepairDistributedExpenseCreationOperation(models.Model):
    """One durable tenant distributed-expense creation request."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    distributed_expense = models.ForeignKey("finance.DistributedExpense", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"],
            name="uniq_repair_distributed_expense_create_op",
        )]


class RepairStaffCreationOperation(models.Model):
    """One durable request to create a tenant staff account."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    member = models.ForeignKey(OrganizationMember, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organization", "operation_key"], name="uniq_repair_staff_create_operation",
        )]


class RepairDeviceCatalogCreationOperation(models.Model):
    """One durable creation request for a tenant device catalog entry."""

    class Kind(models.TextChoices):
        DEVICE_TYPE = "device_type", "Тип устройства"
        BRAND = "brand", "Бренд"
        MODEL = "model", "Модель"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    device_type = models.ForeignKey("crm.CRMDeviceType", on_delete=models.PROTECT, null=True, blank=True)
    brand = models.ForeignKey("crm.CRMBrand", on_delete=models.PROTECT, null=True, blank=True)
    device_model = models.ForeignKey("crm.CRMDeviceModel", on_delete=models.PROTECT, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "kind", "operation_key"], name="uniq_repair_device_catalog_create_op"),
            models.CheckConstraint(condition=(
                models.Q(kind="device_type", device_type__isnull=False, brand__isnull=True, device_model__isnull=True)
                | models.Q(kind="brand", device_type__isnull=True, brand__isnull=False, device_model__isnull=True)
                | models.Q(kind="model", device_type__isnull=True, brand__isnull=True, device_model__isnull=False)
            ), name="repair_device_catalog_kind_result_match"),
        ]


class OrganizationRepairStatus(models.Model):
    """Tenant display status; system_state remains the business-rule source."""

    class SystemState(models.TextChoices):
        ACCEPTED = "accepted", "Принято"
        DIAGNOSTIC = "diagnostic", "Диагностика"
        APPROVAL = "approval", "Ожидает согласования"
        WAITING_PART = "waiting_part", "Ожидает деталь"
        REPAIR = "repair", "В ремонте"
        READY = "ready", "Готово к выдаче"
        ISSUED = "issued", "Выдано"
        CANCELED = "canceled", "Отказ / отмена"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="repair_statuses")
    system_state = models.CharField(max_length=20, choices=SystemState.choices)
    name = models.CharField(max_length=80)
    color = models.CharField(max_length=7, default="#64748B")
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("display_order", "name", "id")
        constraints = [
            models.UniqueConstraint(RepairStatusICULower("name"), "organization", name="repair_status_org_name_ci_uniq"),
            models.UniqueConstraint(fields=("organization", "system_state"), condition=models.Q(is_system=True), name="repair_status_org_system_uniq"),
            models.UniqueConstraint(fields=("organization", "id"), name="repair_status_org_id_uniq"),
            models.UniqueConstraint(fields=("organization", "id", "system_state"), name="repair_status_org_id_state_uniq"),
            models.CheckConstraint(condition=models.Q(system_state__in=("accepted", "diagnostic", "approval", "waiting_part", "repair", "ready", "issued", "canceled")), name="repair_status_system_state_valid"),
            models.CheckConstraint(condition=models.Q(is_system=True) | models.Q(system_state__in=("accepted", "diagnostic", "approval", "waiting_part", "repair")), name="repair_custom_state_allowed"),
            models.CheckConstraint(condition=models.Q(is_system=False) | models.Q(is_active=True), name="repair_system_status_active"),
        ]


class OrganizationRepairTransition(models.Model):
    """Configured edge; future mutations must also pass CRMOrder.TRANSITIONS."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="repair_transitions")
    from_status = models.ForeignKey(OrganizationRepairStatus, on_delete=models.PROTECT, related_name="outgoing_transitions")
    to_status = models.ForeignKey(OrganizationRepairStatus, on_delete=models.PROTECT, related_name="incoming_transitions")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("organization", "from_status", "to_status"), name="repair_transition_org_pair_uniq"),
            models.CheckConstraint(condition=~models.Q(from_status=models.F("to_status")), name="repair_transition_not_self"),
        ]


class RepairWorkflowCreationOperation(models.Model):
    """Immutable result of one status or transition creation request."""

    class Kind(models.TextChoices):
        STATUS = "status", "Статус"
        TRANSITION = "transition", "Переход"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    operation_key = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    status = models.ForeignKey(OrganizationRepairStatus, on_delete=models.PROTECT, null=True, blank=True)
    transition = models.ForeignKey(OrganizationRepairTransition, on_delete=models.PROTECT, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("organization", "kind", "operation_key"), name="repair_workflow_create_op_uniq"),
            models.CheckConstraint(condition=(
                models.Q(kind="status", status__isnull=False, transition__isnull=True)
                | models.Q(kind="transition", status__isnull=True, transition__isnull=False)
            ), name="repair_workflow_create_kind_result"),
        ]


class RepairWorkLog(models.Model):
    """Immutable factual repair work, separate from priced CRMWorkItem rows."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    order = models.ForeignKey("crm.CRMOrder", on_delete=models.PROTECT, related_name="performed_work_logs")
    task = models.ForeignKey("RepairTask", on_delete=models.PROTECT, null=True, blank=True, related_name="results")
    price_item = models.ForeignKey("crm.CRMWorkItem", on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="factual_results")
    description = models.TextField(max_length=2000)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [models.UniqueConstraint(
            fields=("organization", "operation_key"), name="repair_work_log_org_key_uniq",
        )]


class RepairTask(models.Model):
    """Operational work only; CRMWorkItem remains the sole priced line."""

    class State(models.TextChoices):
        PLANNED = "planned", "Запланирована"
        IN_PROGRESS = "in_progress", "Выполняется"
        DONE = "done", "Выполнена"
        CANCELED = "canceled", "Отменена"

    class ResultKind(models.TextChoices):
        WORK_DONE = "work_done", "Работа выполнена"
        NO_REPAIR_NEEDED = "no_repair_needed", "Ремонт не требуется"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    order = models.ForeignKey("crm.CRMOrder", on_delete=models.PROTECT, related_name="repair_tasks")
    title = models.CharField(max_length=180)
    plan_description = models.TextField(max_length=2000, blank=True)
    executor = models.ForeignKey("finance.Employee", on_delete=models.PROTECT, null=True, blank=True)
    is_required = models.BooleanField(default=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.PLANNED)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    result_kind = models.CharField(max_length=20, choices=ResultKind.choices, null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    price_item = models.OneToOneField("crm.CRMWorkItem", on_delete=models.PROTECT, null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [models.CheckConstraint(
            condition=(
                Q(state="planned", started_at__isnull=True, completed_at__isnull=True)
                | Q(state="in_progress", started_at__isnull=False, completed_at__isnull=True)
                | Q(state="done", started_at__isnull=False, completed_at__isnull=False)
                | Q(state="canceled", completed_at__isnull=True)
            ), name="repair_task_state_times_valid",
        ), models.CheckConstraint(
            condition=Q(price_item__isnull=True) | Q(is_required=True),
            name="repair_task_optional_has_no_price",
        )]
        indexes = [models.Index(fields=("organization", "order", "state"), name="repair_task_org_order_state")]


class RepairTaskPartLink(models.Model):
    """Association with an existing installation, without a stock or cost movement."""

    task = models.ForeignKey(RepairTask, on_delete=models.PROTECT, related_name="part_links")
    part_usage = models.ForeignKey("crm.CRMOrderPartUsage", on_delete=models.PROTECT)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("task", "part_usage"), name="repair_task_part_unique")]


class RepairTaskEvent(models.Model):
    """Append-only task operation and its idempotent result."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    order = models.ForeignKey("crm.CRMOrder", on_delete=models.PROTECT)
    task = models.ForeignKey(RepairTask, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=24)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    old_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    revision = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [models.UniqueConstraint(fields=("organization", "operation_key"), name="repair_task_event_org_key_uniq")]


class RepairWorkAgreement(models.Model):
    """Immutable approved scope; CRMWorkItem and CRMOrder remain the price sources."""

    class State(models.TextChoices):
        APPROVED = "approved", "Согласовано"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    order = models.ForeignKey("crm.CRMOrder", on_delete=models.PROTECT, related_name="work_agreements")
    version = models.PositiveIntegerField()
    state = models.CharField(max_length=12, choices=State.choices, default=State.APPROVED)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    scope = models.JSONField()
    scope_hash = models.CharField(max_length=64)
    note = models.CharField(max_length=500)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    approved_at = models.DateTimeField(auto_now_add=True)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)

    class Meta:
        ordering = ("-version", "-pk")
        constraints = [
            models.UniqueConstraint(fields=("order", "version"), name="repair_work_agreement_order_version_uniq"),
            models.UniqueConstraint(fields=("organization", "operation_key"), name="repair_work_agreement_org_key_uniq"),
            models.CheckConstraint(condition=Q(amount__gte=0), name="repair_work_agreement_amount_nonnegative"),
            models.CheckConstraint(condition=Q(state="approved"), name="repair_work_agreement_approved_only"),
        ]


# Register isolated business models without adding another deployment app.


class ExperimentalRepairWorkspace(models.Model):
    """An explicitly enrolled test order; never enabled in the working CRM."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    order = models.OneToOneField("crm.CRMOrder", on_delete=models.PROTECT, related_name="experimental_repair")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class RepairWork(models.Model):
    """One priced and performed work line in the isolated repair prototype."""
    class State(models.TextChoices):
        ACTIVE = "active", "Действует"
        VOID = "void", "Отменена"

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    workspace = models.ForeignKey(ExperimentalRepairWorkspace, on_delete=models.PROTECT, related_name="works")
    projection = models.OneToOneField("crm.CRMWorkItem", on_delete=models.PROTECT, null=True, blank=True, related_name="repair_work_source")
    name = models.CharField(max_length=180)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    result = models.TextField(blank=True, max_length=2000)
    executor = models.ForeignKey("finance.Employee", null=True, blank=True, on_delete=models.PROTECT)
    state = models.CharField(max_length=8, choices=State.choices, default=State.ACTIVE)
    revision = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="new_repair_works_created")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="new_repair_works_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def total(self):
        return self.quantity * self.unit_price

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="new_repair_work_quantity_positive"),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name="new_repair_work_price_nonnegative"),
            models.CheckConstraint(condition=Q(state__in=("active", "void")), name="new_repair_work_state_valid"),
        ]


class RepairWorkChange(models.Model):
    """Append-only work history and idempotent operation response."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    work = models.ForeignKey(RepairWork, on_delete=models.PROTECT, related_name="changes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    action = models.CharField(max_length=8)
    before = models.JSONField()
    after = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("organization", "operation_key"), name="new_repair_work_change_key_unique")]


class RepairCompletionOperation(models.Model):
    """One idempotent, atomically completed experimental repair."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    workspace = models.OneToOneField(ExperimentalRepairWorkspace, on_delete=models.PROTECT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('organization', 'operation_key'), name='new_repair_completion_org_key_uniq')]


class RepairAdvanceOperation(models.Model):
    """Idempotent authorization of an advance for a new repair."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    workspace = models.ForeignKey(ExperimentalRepairWorkspace, on_delete=models.PROTECT, related_name='advances')
    payment = models.OneToOneField('crm.CRMCustomerPayment', on_delete=models.PROTECT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    agreed_amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('organization', 'operation_key'), name='new_repair_advance_org_key_uniq')]


class RepairSystemPolicy(models.Model):
    """Explicit opt-in for future orders; existing workspaces are unaffected."""
    organization = models.OneToOneField(Organization, on_delete=models.PROTECT, primary_key=True)
    enabled = models.BooleanField(default=False)
