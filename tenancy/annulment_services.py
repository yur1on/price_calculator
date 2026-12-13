"""Owner-only logical order removal. Cash, issue date and audit trail survive."""
from uuid import UUID
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from crm.models import CRMOrder, CRMOrderPartUsage, CRMEvent
from finance.models import OrderAnnulment, PartItem, RepairPart
from .lifecycle_services import require_lifecycle_writer
from .models import OrganizationMember
from .issued_price_services import correct_issued_price


@transaction.atomic
def annul_order(*, organization, user, member, pk, reason, return_parts, operation_key, confirmed):
    writer = require_lifecycle_writer(organization=organization, user=user, member=member, lock=True)
    if writer.role != OrganizationMember.Role.OWNER:
        raise PermissionDenied
    reason = (reason or "").strip()
    if not confirmed or not reason or len(reason) > 2000 or not isinstance(return_parts, bool):
        raise ValidationError("Подтвердите удаление, укажите причину и судьбу деталей.")
    try:
        key = UUID(str(operation_key))
    except (ValueError, TypeError):
        raise ValidationError("Некорректный ключ операции.")
    order = CRMOrder.objects.select_for_update().filter(pk=pk, organization=organization).first()
    if order is None:
        raise Http404
    existing = OrderAnnulment.objects.filter(order=order).first()
    if existing:
        if (existing.operation_key, existing.reason, existing.return_parts, existing.actor_id) != (key, reason, return_parts, user.pk):
            raise ValidationError("Заказ уже аннулирован.")
        return existing
    usages = list(CRMOrderPartUsage.objects.select_for_update().filter(order=order, status="installed"))
    items = list(PartItem.objects.select_for_update().filter(pk__in=[u.part_item_id for u in usages]))
    if any(item.receipt.organization_id != organization.pk or item.status != PartItem.Status.INSTALLED for item in items):
        raise ValidationError("Складские данные требуют сверки.")
    repair = order.finance_repair
    if any(usage.finance_repair_id != order.finance_repair_id for usage in usages):
        raise ValidationError("Финансовая принадлежность списаний требует сверки.")
    original_price = order.final_price
    original_cost = repair.part_cost if repair else 0
    if repair:
        cost_returned = sum((u.unit_cost_snapshot for u in usages), 0) if return_parts else 0
        if cost_returned > original_cost:
            raise ValidationError("Стоимость деталей требует сверки.")
        correct_issued_price(organization=organization, user=user, member=member, pk=pk,
            new_price=0, expected_price=repair.revenue, reason="Аннулирование: " + reason,
            operation_key=key, _annulment=True, _new_part_cost=original_cost-cost_returned)
    else:
        # An advance on an unissued order is still real cash owed to the client.
        CRMOrder.objects.filter(pk=order.pk).update(final_price=0)
    if return_parts:
        for usage in usages:
            # Reuse the stock return accounting. The CRM usage remains as history.
            part = RepairPart.objects.select_for_update().filter(repair_id=usage.finance_repair_id, part_item_id=usage.part_item_id).first()
            if part is None:
                raise ValidationError("Связь складского списания отсутствует; требуется сверка.")
            part.delete()
            CRMOrderPartUsage.objects.filter(pk=usage.pk).update(status="removed", removed_at=timezone.now(), removed_by=user)
    record = OrderAnnulment.objects.create(order=order, actor=user, operation_key=key, reason=reason,
        return_parts=return_parts, original_price=original_price, original_cost=original_cost)
    CRMEvent.objects.create(order=order, author=user, event_type=CRMEvent.Type.STATUS,
        description=f"Заказ аннулирован. Причина: {reason}. Детали: {'возвращены' if return_parts else 'не возвращены'}. Клиентские платежи сохранены.")
    return record
