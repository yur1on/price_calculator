"""Tenant entry points for the existing warehouse and repair accounting."""

import uuid
import hashlib
import json
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import Http404
from django.utils import timezone

from crm.models import CRMOrder, CRMOrderPartUsage
from crm.services import install_part, return_part
from finance.models import PartCatalog, PartItem, StockReceipt, Supplier, SupplierPayment

from .finance_services import require_finance
from .models import FinancialPermissionGrant, Organization, OrganizationMember, StockReceiptSubmission
from .order_services import order_writable_by_member


def require_purchasing(request):
    return require_finance(
        request.organization, request.user, request.tenant.member,
        FinancialPermissionGrant.Code.MANAGE_PURCHASING,
    )


def require_stock_view(request):
    if request.tenant.role == OrganizationMember.Role.MASTER:
        from .staff_services import approved_master
        return approved_master(request.organization, request.user, request.tenant.member)
    return require_purchasing(request)


def _operational_stock_member(request):
    """Warehouse rights are separate from supplier settlements and finance."""
    if request.organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    if request.tenant.role == OrganizationMember.Role.MASTER:
        from .staff_services import approved_master
        return approved_master(request.organization, request.user, request.tenant.member)
    return require_purchasing(request)


def can_view_purchase_cost(request):
    try:
        _operational_stock_member(request)
    except PermissionDenied:
        return False
    return True


def can_receive_stock(request):
    try:
        _operational_stock_member(request)
    except PermissionDenied:
        return False
    return True


def require_stock_receipt(request):
    return _operational_stock_member(request)


def receipt_request_hash(values):
    """Digest the validated source fields, never mutable StockReceipt values."""
    canonical = {
        "supplier": values["supplier"].pk,
        "part_name": values["part_name"].strip(),
        "quantity": values["quantity"],
        "unit_cost": str(values["unit_cost"].quantize(Decimal("0.01"))),
        "date": values["date"].isoformat(),
        "warranty_days": values["warranty_days"],
        "comment": values["comment"],
    }
    if values.get("order_number"):
        # Empty numbers retain the historical digest for retries of older forms.
        canonical["order_number"] = values["order_number"]
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def receipt_hash_column_available():
    """Allow the existing Django intake to run until migration 0022 is applied."""
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(
            cursor, StockReceiptSubmission._meta.db_table,
        )
    return any(column.name == "request_hash" for column in columns)


@transaction.atomic
def save_supplier(request, values, pk=None):
    require_purchasing(request)
    if pk is None:
        supplier = Supplier(organization=request.organization)
    else:
        supplier = Supplier.objects.select_for_update().filter(
            pk=pk, organization=request.organization,
        ).first()
        if supplier is None:
            raise Http404
    for field in ("name", "contact_person", "phone", "messenger", "comment", "is_active"):
        setattr(supplier, field, values[field])
    supplier.full_clean()
    supplier.save()
    return supplier


@transaction.atomic
def create_receipt(request, values):
    require_stock_receipt(request)
    key = values["operation_key"]
    if not isinstance(key, uuid.UUID):
        raise ValidationError("Неверный ключ операции.")
    request_hash = receipt_request_hash(values)
    hash_supported = receipt_hash_column_available()
    if hash_supported:
        existing = StockReceiptSubmission.objects.filter(
            organization=request.organization, key=key,
        ).select_related("receipt").first()
        if existing:
            if existing.request_hash is None:
                raise ValidationError("Исходные данные старого поступления неизвестны. Откройте новую форму.")
            if existing.request_hash != request_hash:
                raise ValidationError("Этот ключ уже использован для другого поступления.")
            return existing.receipt
    else:
        # Transitional local schema: preserve the old Django form without
        # pretending to know an original payload hash that was never stored.
        receipt_id = StockReceiptSubmission.objects.filter(
            organization=request.organization, key=key,
        ).values_list("receipt_id", flat=True).first()
        if receipt_id:
            return StockReceipt.objects.get(pk=receipt_id)
    supplier = Supplier.objects.select_for_update().filter(
        pk=values["supplier"].pk, organization=request.organization, is_active=True,
    ).first()
    if supplier is None:
        raise ValidationError("Выберите поставщика этой мастерской.")
    name = values["part_name"].strip()
    if not name:
        raise ValidationError("Укажите наименование запчасти.")
    part, _ = PartCatalog.objects.get_or_create(
        organization=request.organization, brand="", device_model="", name=name,
    )
    receipt = StockReceipt(
        organization=request.organization, supplier=supplier, part=part,
        quantity=values["quantity"], unit_cost=values["unit_cost"],
        date=values["date"], warranty_days=values["warranty_days"],
        order_number=values.get("order_number", ""), comment=values["comment"],
    )
    receipt.save()  # Database trigger creates exactly quantity PartItem rows.
    try:
        with transaction.atomic():
            if hash_supported:
                StockReceiptSubmission.objects.create(
                    organization=request.organization, key=key, receipt=receipt, request_hash=request_hash,
                )
            else:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO tenancy_stockreceiptsubmission (organization_id, key, receipt_id, created_at) "
                        "VALUES (%s, %s, %s, %s)",
                        [request.organization.pk, key, receipt.pk, timezone.now()],
                    )
    except IntegrityError:
        # A concurrent duplicate submitted the same token. Its transaction
        # cannot commit while this one owns the receipt, so let the outer
        # transaction roll back rather than leave a second receipt.
        raise ValidationError("Это поступление уже обрабатывается. Обновите страницу.")
    return receipt


@transaction.atomic
def create_supplier_payment(request, values, supplier_id):
    require_purchasing(request)
    supplier = Supplier.objects.select_for_update().filter(
        pk=supplier_id, organization=request.organization,
    ).first()
    if supplier is None:
        raise Http404
    row = SupplierPayment(
        organization=request.organization, supplier=supplier,
        date=values["date"], amount=values["amount"],
        payment_method=values["payment_method"], comment=values["comment"],
    )
    row.save()
    return row


def _visible_order(request, order_id):
    order_writable_by_member(
        request.organization, request.user, request.tenant.member, order_id,
    )
    order = CRMOrder.objects.select_for_update(of=("self",)).select_related("finance_repair").filter(
        pk=order_id, organization=request.organization,
    ).first()
    if order is None:
        raise Http404
    if request.tenant.role == OrganizationMember.Role.MASTER and order.employee_id != request.tenant.member.employee_id:
        raise Http404
    return order


@transaction.atomic
def install_tenant_part(request, order_id, item_id):
    require_stock_view(request)
    order = _visible_order(request, order_id)
    from .work_services import require_new_repair_completion
    require_new_repair_completion(order)
    item = PartItem.objects.filter(
        pk=item_id, receipt__organization=request.organization,
        receipt__supplier__organization=request.organization,
        receipt__part__organization=request.organization,
    ).first()
    if item is None:
        raise Http404
    return install_part(order, item.pk, request.user)


@transaction.atomic
def return_tenant_part(request, order_id, usage_id):
    require_stock_view(request)
    _visible_order(request, order_id)
    usage = CRMOrderPartUsage.objects.filter(
        pk=usage_id, order_id=order_id,
        order__organization=request.organization,
        part_item__receipt__organization=request.organization,
    ).first()
    if usage is None:
        raise Http404
    return return_part(usage, request.user)
