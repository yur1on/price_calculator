"""Append-only correction of an untouched tenant stock receipt."""

import hashlib
import json
from decimal import Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import F
from django.http import Http404

from crm.models import CRMOrderPartUsage
from finance.models import (
    PartItem, RepairPart, StockReceipt, SupplierPayment, SupplierReturn,
    WarehouseIssue, WarrantyClaim,
)

from .models import Organization, StockReceiptCorrection
from .stock_services import create_receipt, require_stock_receipt


def receipt_corrections_available():
    return StockReceiptCorrection._meta.db_table in connection.introspection.table_names()


def _correction_columns():
    table = StockReceiptCorrection._meta.db_table
    if not receipt_corrections_available():
        return set()
    with connection.cursor() as cursor:
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


def receipt_corrections_writable():
    # An earlier installed 0044 may have the operation table without name snapshots.
    # It must remain readable, but the current writer needs every model column.
    return {field.column for field in StockReceiptCorrection._meta.concrete_fields} <= _correction_columns()


def receipt_correction_rows():
    """Read both deployed table versions without omitting accounting adjustments."""
    columns = _correction_columns()
    snapshots = ("original_part_name", "original_supplier_name")
    return StockReceiptCorrection.objects.defer(*(name for name in snapshots if name not in columns)).annotate(
        source_part_name=F("original_part_name" if "original_part_name" in columns else "original_receipt__part__name"),
        source_supplier_name=F("original_supplier_name" if "original_supplier_name" in columns else "original_receipt__supplier__name"),
    )


def correction_hash(source_id, values, order_number):
    data = {
        "source": source_id, "supplier": values["supplier"].pk,
        "part_name": values["part_name"].strip(), "quantity": values["quantity"],
        "unit_cost": str(values["unit_cost"].quantize(Decimal("0.01"))),
        "date": values["date"].isoformat(), "warranty_days": values["warranty_days"],
        "order_number": order_number, "comment": values["comment"],
    }
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _has_item_history(item_ids):
    return (
        CRMOrderPartUsage.objects.filter(part_item_id__in=item_ids).exists()
        or RepairPart.objects.filter(part_item_id__in=item_ids).exists()
        or WarehouseIssue.objects.filter(source_receipt__items__pk__in=item_ids).exists()
        or SupplierReturn.objects.filter(part_item_id__in=item_ids).exists()
        or SupplierReturn.objects.filter(replacement_part_item_id__in=item_ids).exists()
        or WarrantyClaim.objects.filter(part_item_id__in=item_ids).exists()
        or WarrantyClaim.objects.filter(replacement_part_item_id__in=item_ids).exists()
    )


def correction_blocker(source, items=None):
    if not receipt_corrections_writable():
        return "Корректировки поступлений недоступны: схема базы не обновлена. Обратитесь к администратору."
    if StockReceiptCorrection.objects.filter(original_receipt=source).exists():
        return "Эта партия уже исправлена. Откройте актуальное поступление."
    items = list(items) if items is not None else list(PartItem.objects.filter(receipt=source))
    item_ids = [item.pk for item in items]
    if len(items) != source.quantity or any(item.status != PartItem.Status.IN_STOCK or item.warehouse_issue_id for item in items):
        return "Партия уже использовалась или не полностью доступна. Закупочные поля менять нельзя."
    if _has_item_history(item_ids) or SupplierPayment.objects.filter(receipt=source).exists():
        return "У партии есть складская или платёжная история. Её закупочные поля менять нельзя."
    return ""


@transaction.atomic
def correct_receipt(request, *, source_id, values, order_number, revision, current_revision):
    """Replace a never-used batch; original units and purchasing row remain auditable."""
    require_stock_receipt(request)
    if not receipt_corrections_writable():
        raise ValidationError("Корректировки поступлений недоступны: схема базы не обновлена. Обратитесь к администратору.")
    key = values["operation_key"]
    if not isinstance(key, UUID):
        raise ValidationError("Неверный ключ корректировки.")
    digest = correction_hash(source_id, values, order_number)
    organization = Organization.objects.select_for_update().filter(pk=request.organization.pk, is_active=True).first()
    if organization is None:
        raise Http404
    previous = StockReceiptCorrection.objects.select_related("replacement_receipt__part", "replacement_receipt__supplier").filter(
        organization=organization, operation_key=key,
    ).first()
    if previous:
        if previous.author_id != request.user.pk or previous.original_receipt_id != source_id or previous.request_hash != digest:
            raise ValidationError("Ключ корректировки уже использован для других данных.")
        return previous.replacement_receipt, False
    source = StockReceipt.objects.select_for_update(of=("self",)).select_related("part", "supplier").filter(
        pk=source_id, organization=organization,
        part__organization=organization, supplier__organization=organization,
    ).first()
    if source is None:
        raise Http404
    if revision != current_revision(source):
        raise ValidationError("Поступление изменилось. Обновите форму и проверьте значения.")
    items = list(PartItem.objects.select_for_update().filter(receipt=source).order_by("pk"))
    item_ids = [item.pk for item in items]
    blocker = correction_blocker(source, items)
    if blocker:
        raise ValidationError(blocker)
    if values["supplier"].organization_id != organization.pk:
        raise ValidationError("Поставщик относится к другой мастерской.")
    replacement = create_receipt(request, values)
    PartItem.objects.filter(pk__in=item_ids).update(status=PartItem.Status.WRITTEN_OFF)
    StockReceiptCorrection.objects.create(
        organization=organization, original_receipt=source, replacement_receipt=replacement,
        operation_key=key, author=request.user, request_hash=digest,
        original_part_name=source.part.name, original_supplier_name=source.supplier.name,
    )
    return replacement, True
