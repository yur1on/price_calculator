"""Tenant physical supplier returns; financial settlement is deliberately separate."""

import hashlib
import json
from datetime import date
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.http import Http404

from crm.models import CRMOrderPartUsage
from finance.models import PartItem, RepairPart, SupplierReturn, WarrantyClaim

from .models import Organization, RepairSupplierReturnOperation
from .stock_services import require_stock_receipt


def supplier_return_schema_ready():
    """Require both uniqueness constraints in the installed schema."""
    try:
        with connection.cursor() as cursor:
            tables = set(connection.introspection.table_names(cursor))
            return_table = SupplierReturn._meta.db_table
            operation_table = RepairSupplierReturnOperation._meta.db_table
            if not {return_table, operation_table} <= tables:
                return False
            return_constraints = connection.introspection.get_constraints(cursor, return_table)
            operation_constraints = connection.introspection.get_constraints(cursor, operation_table)
        return_unique = return_constraints.get("uniq_supplier_return_part_item", {})
        operation_unique = operation_constraints.get("uniq_repair_supplier_return_operation", {})
        return (return_unique.get("unique") and return_unique.get("columns") == ["part_item_id"]
                and operation_unique.get("unique")
                and operation_unique.get("columns") == ["organization_id", "operation_key"])
    except DatabaseError:
        return False


def return_request_digest(*, item_id, supplier_id, returned_on, reason):
    canonical = {"item": item_id, "supplier": supplier_id,
                 "date": returned_on.isoformat(), "reason": reason}
    return hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


@transaction.atomic
def create_physical_supplier_return(request, *, item_id, supplier_id, returned_on, reason, operation_key):
    require_stock_receipt(request)
    if not isinstance(operation_key, UUID) or not isinstance(returned_on, date):
        raise ValidationError("Неверный ключ или дата возврата.")
    reason = (reason or "").strip()
    if not reason or len(reason) > 200:
        raise ValidationError("Укажите причину возврата длиной до 200 символов.")
    organization = Organization.objects.select_for_update().filter(
        pk=request.organization.pk, is_active=True,
        business_type=Organization.BusinessType.DEVICE_REPAIR,
    ).first()
    if organization is None:
        raise Http404
    digest = return_request_digest(item_id=item_id, supplier_id=supplier_id,
                                   returned_on=returned_on, reason=reason)
    previous = RepairSupplierReturnOperation.objects.select_related("supplier_return").filter(
        organization=organization, operation_key=operation_key,
    ).first()
    if previous:
        if previous.author_id != request.user.pk or previous.request_digest != digest:
            raise ValidationError("Ключ уже использован для другого возврата.")
        return previous.supplier_return, False

    item = PartItem.objects.select_for_update(of=("self",)).select_related(
        "receipt__supplier", "receipt__part",
    ).filter(pk=item_id, receipt__organization=organization,
             receipt__supplier__organization=organization,
             receipt__part__organization=organization).first()
    if item is None:
        raise Http404
    if item.receipt.supplier_id != supplier_id:
        raise ValidationError("Поставщик не соответствует поступлению детали.")
    if item.status != PartItem.Status.IN_STOCK or item.warehouse_issue_id:
        raise ValidationError("Вернуть поставщику можно только свободную деталь на складе.")
    if (SupplierReturn.objects.filter(part_item=item).exists()
            or CRMOrderPartUsage.objects.filter(part_item=item, status=CRMOrderPartUsage.Status.INSTALLED).exists()
            or RepairPart.objects.filter(part_item=item).exists()
            or WarrantyClaim.objects.filter(part_item=item).exists()
            or WarrantyClaim.objects.filter(replacement_part_item=item).exists()):
        raise ValidationError("История детали препятствует возврату поставщику.")

    row = SupplierReturn(
        organization=organization, supplier=item.receipt.supplier,
        part_item=item, date=returned_on, reason=reason,
        status=SupplierReturn.Status.SENT,
    )
    row.save()
    RepairSupplierReturnOperation.objects.create(
        organization=organization, operation_key=operation_key, author=request.user,
        supplier_return=row, request_digest=digest,
    )
    return row, True
