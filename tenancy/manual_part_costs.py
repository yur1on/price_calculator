"""Internal purchases made for a repair without creating any stock movements."""

import json
import re
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch

from crm.models import CRMEvent
from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .services import has_financial_permission

EVENT_DESCRIPTION = "Учтена покупка запчасти без склада."
MAX_AMOUNT = Decimal("9999999999.99")
MAX_PARTS = 20


def can_record_manual_parts(organization, member):
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        return False
    return member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(
            member=member, code=FinancialPermissionGrant.Code.MANAGE_PURCHASING,
        )
    )


def clean_manual_parts(raw):
    if raw is None:
        return []
    message = "Укажите название детали и закупочную стоимость больше нуля с точностью до двух знаков."
    if len(raw) > 16000:
        raise ValidationError("Можно записать до 20 покупок без склада.")
    try:
        rows = json.loads(raw)
    except ValueError as exc:
        raise ValidationError(message) from exc
    if not isinstance(rows, list) or len(rows) > MAX_PARTS:
        raise ValidationError("Можно записать до 20 покупок без склада.")
    cleaned = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"name", "cost"}:
            raise ValidationError(message)
        name, cost = row["name"], row["cost"]
        if (
            not isinstance(name, str) or not 1 <= len(name.strip()) <= 180
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in name)
            or not isinstance(cost, str) or not re.fullmatch(r"[0-9]{1,10}(?:[.,][0-9]{1,2})?", cost.strip())
        ):
            raise ValidationError(message)
        amount = Decimal(cost.strip().replace(",", "."))
        if amount <= 0:
            raise ValidationError(message)
        cleaned.append({"name": name.strip(), "cost": str(amount.quantize(Decimal("0.01")))})
    validate_manual_part_total(manual_part_total(cleaned))
    return cleaned


def manual_part_total(parts):
    return sum((Decimal(part["cost"]) for part in parts), Decimal("0.00"))


def validate_manual_part_total(amount):
    if amount > MAX_AMOUNT:
        raise ValidationError("Суммарная себестоимость деталей превышает допустимую сумму.")


def manual_part_events():
    return CRMEvent.objects.filter(
        event_type=CRMEvent.Type.PART, description=EVENT_DESCRIPTION, operation_key__isnull=False,
    ).order_by("pk")


def manual_parts_prefetch():
    return Prefetch("events", queryset=manual_part_events(), to_attr="recorded_manual_part_events")


def _part(event):
    return {"name": event.old_value, "cost": event.new_value}


def manual_parts_from_events(events):
    return [_part(event) for event in events]


def manual_parts_for_order(order_id, organization, operation_key=None):
    events = manual_part_events().filter(order_id=order_id, order__organization=organization)
    if operation_key is not None:
        events = events.filter(operation_key=operation_key)
    return manual_parts_from_events(events)


def record_manual_parts(*, order, user, operation_key, parts):
    if not parts:
        return
    if order.finance_repair_id:
        finance = order.finance_repair
        if finance.organization_id != order.organization_id or finance.employee_id != order.employee_id:
            raise ValidationError("Финансовая запись ремонта требует сверки.")
        if finance.payroll_snapshots.exists():
            raise ValidationError("Ремонт уже включён в закрытый расчёт зарплаты.")
        previous_cost = finance.part_cost
    else:
        previous_cost = Decimal("0.00")
    validate_manual_part_total(previous_cost + manual_part_total(parts))
    CRMEvent.objects.bulk_create([
        CRMEvent(order=order, author=user, event_type=CRMEvent.Type.PART,
                 description=EVENT_DESCRIPTION, old_value=part["name"], new_value=part["cost"],
                 operation_key=operation_key)
        for part in parts
    ])
