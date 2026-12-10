"""Tenant-scoped repair works, completion and advances."""
import hashlib
import json
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Sum
from django.http import Http404

from crm.models import CRMCustomerPayment, CRMOrder, CRMWorkItem
from .lifecycle_services import _locked_order
from .manual_part_costs import can_record_manual_parts, clean_manual_parts, record_manual_parts
from .models import ExperimentalRepairWorkspace, Organization, RepairTask, RepairWork, RepairWorkChange, RepairWorkLog
from .work_services import require_work_writer


class WorkConflict(ValidationError):
    pass


def _test_only():
    from .work_policy_services import new_repair_schema_available
    if not new_repair_schema_available():
        raise Http404


def _prototype_only():
    if not getattr(settings, 'ENABLE_EXPERIMENTAL_REPAIR_TESTS', False) or connection.vendor != 'postgresql' or connection.settings_dict['NAME'] != 'tehsfera_test_pytest':
        raise Http404


def _context(organization, user, member, order_id):
    _test_only()
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    Organization.objects.select_for_update().get(pk=organization.pk)
    writer = require_work_writer(organization=organization, user=user, member=member, lock=True)
    order = _locked_order(organization, order_id, writer)
    return order


def _clean_order(order):
    if order.status not in (CRMOrder.Status.ACCEPTED, CRMOrder.Status.DIAGNOSTIC, CRMOrder.Status.REPAIR, CRMOrder.Status.WAITING_PART):
        raise ValidationError('Редактирование для этого состояния ремонта недоступно.')
    workspace = ExperimentalRepairWorkspace.objects.filter(order=order, organization_id=order.organization_id).first()
    if order.final_price is not None or order.finance_repair_id:
        raise ValidationError('Работы нельзя менять после фиксации итоговой цены или финансового ремонта.')
    payments = CRMCustomerPayment.objects.filter(organization_id=order.organization_id, order=order)
    ledger = payments.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    if ledger != order.paid_amount:
        raise WorkConflict('Сумма предоплаты не совпадает с журналом платежей.')
    if order.paid_amount or order.agreed_price:
        if not workspace:
            raise ValidationError('Существующие финансовые записи нельзя переносить автоматически.')
        advances = workspace.advances.select_related('payment')
        if (advances.count() != payments.count() or not advances.exists()
                or advances.exclude(agreed_amount=order.agreed_price).exists()
                or set(advances.values_list('payment_id', flat=True)) != set(payments.values_list('pk', flat=True))
                or order.paid_amount > order.agreed_price):
            raise WorkConflict('Предоплата или согласованная стоимость требуют отдельной сверки.')
    projected = []
    if workspace:
        for work in workspace.works.select_related('projection'):
            if work.state == RepairWork.State.VOID:
                if work.projection_id is not None:
                    raise WorkConflict('Отменённая работа содержит финансовую проекцию.')
                continue
            item = work.projection
            if not item or item.order_id != order.pk or (item.name, item.quantity, item.unit_price, item.comment) != (work.name, work.quantity, work.unit_price, work.result):
                raise WorkConflict('Работа и финансовая проекция расходятся. Требуется сверка.')
            projected.append(item.pk)
    if order.work_items.exclude(pk__in=projected).exists() or RepairWorkLog.objects.filter(order=order).exists() or RepairTask.objects.filter(order=order).exists() or order.part_usages.exists():
        raise ValidationError('Заказ содержит несвязанные работы или складские движения. Требуется проверка данных.')


@transaction.atomic
def enroll(*, organization, user, member, order_id):
    _prototype_only()
    order = _context(organization, user, member, order_id)
    _clean_order(order)
    return ExperimentalRepairWorkspace.objects.get_or_create(organization=organization, order=order, defaults={'created_by': user})[0]


def _amount(value, *, positive, max_digits):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number != number.quantize(Decimal('0.01')) or number < 0 or (positive and not number):
            raise ValueError
        if number >= Decimal(10) ** (max_digits - 2):
            raise ValueError
        return number.quantize(Decimal('0.01'))
    except (ValueError, InvalidOperation, TypeError):
        raise ValidationError('Укажите корректное количество и цену с точностью до двух знаков.')


def snapshot(work):
    return {'id': work.pk, 'name': work.name, 'quantity': str(work.quantity), 'unit_price': str(work.unit_price),
            'total': str(work.total.quantize(Decimal('0.01'))), 'result': work.result,
            'executor_id': work.executor_id, 'state': work.state, 'revision': work.revision}


@transaction.atomic
def mutate(*, organization, user, member, order_id, operation_key, action, work_id=None, revision=None,
           name='', quantity='', unit_price='', result=''):
    order = _context(organization, user, member, order_id)
    try:
        key = UUID(str(operation_key))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError('Укажите корректный ключ операции.')
    if action not in ('create', 'update', 'void'):
        raise ValidationError('Неизвестная операция.')
    workspace = ExperimentalRepairWorkspace.objects.filter(organization=organization, order=order).first()
    if workspace is None:
        raise Http404
    if action != 'void':
        name = (name or '').strip()
        result = (result or '').strip()
        if not name or len(name) > 180 or len(result) > 255:
            raise ValidationError('Проверьте название и описание работы.')
        quantity = _amount(quantity, positive=True, max_digits=8)
        unit_price = _amount(unit_price, positive=False, max_digits=12)
        if quantity * unit_price > Decimal('9999999999.99'):
            raise ValidationError('Сумма позиции слишком велика.')
    if action != 'create':
        try:
            work_id, revision = int(work_id), int(revision)
            if work_id < 1 or revision < 0:
                raise ValueError
        except (ValueError, TypeError):
            raise ValidationError('Укажите актуальную ревизию работы.')
    payload = [organization.pk, order.pk, user.pk, action, work_id, revision, name if action != 'void' else '',
               str(quantity) if action != 'void' else '', str(unit_price) if action != 'void' else '', result if action != 'void' else '']
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    previous = RepairWorkChange.objects.filter(organization=organization, operation_key=key).first()
    if previous:
        if previous.request_digest != digest:
            raise WorkConflict('Ключ операции уже использован с другими данными.')
        return previous.after, False
    _clean_order(order)
    if action == 'create':
        work = RepairWork(organization=organization, workspace=workspace, name=name, quantity=quantity,
                          unit_price=unit_price, result=result, executor=order.employee,
                          created_by=user, updated_by=user)
        before = {}
    else:
        work = RepairWork.objects.select_for_update().filter(pk=work_id, organization=organization, workspace=workspace).first()
        if work is None:
            raise Http404
        if work.revision != revision or work.state != RepairWork.State.ACTIVE:
            raise WorkConflict('Работа уже изменилась. Обновите данные.')
        before = snapshot(work)
    if order.paid_amount and action != 'void':
        other_total = sum((item.total for item in workspace.works.filter(state=RepairWork.State.ACTIVE).exclude(pk=work_id)), Decimal('0.00'))
        if other_total + quantity * unit_price > order.agreed_price:
            raise ValidationError('После предоплаты стоимость работ не может превышать согласованную сумму без отдельной корректировки.')
    # The PostgreSQL guard rejects writes by legacy paths. The local flag only
    # exists inside this savepoint and is cleared before control returns.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('tehsfera.repair_projection', 'allow', true)")
        if action == 'create':
            projection = CRMWorkItem(order=order, name=name, quantity=quantity, unit_price=unit_price, comment=result)
            projection.full_clean()
            projection.save()
            work.projection = projection
        elif action == 'update':
            projection = CRMWorkItem.objects.select_for_update().get(pk=work.projection_id, order=order)
            projection.name, projection.quantity, projection.unit_price, projection.comment = name, quantity, unit_price, result
            projection.full_clean()
            projection.save()
            work.name, work.quantity, work.unit_price, work.result = name, quantity, unit_price, result
            work.revision += 1
            work.updated_by = user
        else:
            projection = CRMWorkItem.objects.select_for_update().get(pk=work.projection_id, order=order)
            work.state = RepairWork.State.VOID
            work.projection = None
            work.revision += 1
            work.updated_by = user
        work.full_clean()
        work.save()
        if action == 'void':
            projection.delete()
        after = snapshot(work)
        RepairWorkChange.objects.create(organization=organization, work=work, author=user, operation_key=key,
                                        request_digest=digest, action=action, before=before, after=after)
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('tehsfera.repair_projection', '', true)")
    return after, True


@transaction.atomic
def listing(*, organization, user, member, order_id):
    _test_only()
    from .order_services import order_visible_to_member
    from .models import FinancialPermissionGrant, OrganizationMember
    from .services import has_financial_permission
    order_visible_to_member(organization, user, member, order_id)
    workspace = ExperimentalRepairWorkspace.objects.filter(organization=organization, order_id=order_id).first()
    if workspace is None:
        raise Http404
    can_view = member.role in (OrganizationMember.Role.OWNER, OrganizationMember.Role.MASTER) or (
        member.role == OrganizationMember.Role.ADMIN and has_financial_permission(member=member, code=FinancialPermissionGrant.Code.MANAGE_SERVICE_CATALOG))
    return [snapshot(work) for work in workspace.works.filter(state=RepairWork.State.ACTIVE)] if can_view else []


@transaction.atomic
def complete(*, request, order_id, operation_key, amount, reason, result, part_ids, free_confirmed,
             agreement_confirmed=False, expected_works_total=None, manual_parts_payload=None):
    """Finish a RepairWork order atomically using existing finance and stock services."""
    from .lifecycle_services import change_tenant_status
    from .models import RepairCompletionOperation
    from .price_services import confirm_final_price, make_final_price_operation_key
    from .stock_services import install_tenant_part

    organization, user, member = request.organization, request.user, request.tenant.member
    order = _context(organization, user, member, order_id)
    workspace = ExperimentalRepairWorkspace.objects.filter(organization=organization, order=order).first()
    if workspace is None:
        raise Http404
    try:
        key = UUID(str(operation_key))
        if not isinstance(part_ids, list) or len(part_ids) > 30 or any(type(item) is not int or item < 1 for item in part_ids) or len(set(part_ids)) != len(part_ids):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValidationError('Проверьте ключ операции и выбранные детали.')
    calculate_from_works = expected_works_total is not None
    if calculate_from_works and amount is not None:
        raise ValidationError('Передайте только один способ подтверждения стоимости.')
    amount = _amount(expected_works_total if calculate_from_works else amount, positive=False, max_digits=12)
    reason, result = (reason or '').strip(), (result or '').strip()
    if len(reason) > 500 or len(result) > 200:
        raise ValidationError('Проверьте данные завершения ремонта.')
    manual_parts = clean_manual_parts(manual_parts_payload)
    if manual_parts and not can_record_manual_parts(organization, member):
        raise PermissionDenied
    payload = [organization.pk, workspace.pk, user.pk, str(amount), reason, result,
               sorted(part_ids), free_confirmed is True, agreement_confirmed is True]
    if calculate_from_works:
        payload.append('works_total')
    if manual_parts:
        payload.append(manual_parts)
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    previous = RepairCompletionOperation.objects.filter(organization=organization, operation_key=key).first()
    if previous:
        if previous.request_digest != digest or previous.workspace_id != workspace.pk:
            raise WorkConflict('Ключ завершения уже использован с другими данными.')
        return False
    _clean_order(order)
    if order.status != CRMOrder.Status.REPAIR:
        raise ValidationError('Завершение доступно только для ремонта в работе.')
    if order.paid_amount and amount != order.agreed_price:
        raise ValidationError('После предоплаты итоговая стоимость должна совпадать с согласованной. Для изменения или возврата требуется отдельная корректировка.')
    active = list(workspace.works.filter(state=RepairWork.State.ACTIVE))
    total = order.works_total
    if calculate_from_works:
        if total != amount:
            raise WorkConflict('Итог по работам изменился. Обновите карточку перед завершением.')
        amount = total
    if not result:
        result = '; '.join(work.name for work in active)[:200]
    if not result:
        raise ValidationError('Добавьте выполненную работу, включая работу за 0 BYN для бесплатного ремонта.')
    if amount > 0 and not active:
        raise ValidationError('Для платного ремонта добавьте работу.')
    if amount == 0 and (not free_confirmed or total > 0):
        raise ValidationError('Подтвердите бесплатный ремонт; платные работы не могут иметь нулевой итог.')
    # Restrict the legacy write endpoints to this atomic orchestration only.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('tehsfera.repair_completion', 'allow', true)")
        order.refresh_from_db()
        confirm_final_price(organization=organization, user=user, member=member, order_id=order.pk,
                            expected_agreed=str(order.agreed_price), final_price=str(amount),
                            operation_key=make_final_price_operation_key(organization=organization, order_id=order.pk),
                            unpaid_completion=not order.paid_amount)
        for item_id in part_ids:
            install_tenant_part(request, order.pk, item_id)
        change_tenant_status(organization=organization, user=user, member=member, pk=order.pk,
                             new_status=CRMOrder.Status.READY, workflow_revision=order.workflow_revision,
                             operation_key=key, completion_result=result, completion_confirmed=True)
        if manual_parts:
            order.refresh_from_db()
            record_manual_parts(order=order, user=user, operation_key=key, parts=manual_parts)
        RepairCompletionOperation.objects.create(organization=organization, workspace=workspace, author=user,
                                                  operation_key=key, request_digest=digest)
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('tehsfera.repair_completion', '', true)")
    return True


@transaction.atomic
def accept_advance(*, request, order_id, operation_key, agreed_amount, amount, payment_method, note, confirmed):
    """Agree a preliminary total and record an advance in the existing payment ledger."""
    from .models import RepairAdvanceOperation
    from .payment_services import accept_customer_payment, make_payment_operation_key
    from .price_services import change_agreed_price, make_price_operation_key

    organization, user, member = request.organization, request.user, request.tenant.member
    from .price_services import require_price_manager
    from .payment_services import require_payment_permission, ACCEPT_CODE
    _test_only()
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR:
        raise PermissionDenied
    Organization.objects.select_for_update().get(pk=organization.pk)
    writer = require_price_manager(organization=organization, user=user, member=member, lock=True)
    require_payment_permission(organization=organization, user=user, member=member, code=ACCEPT_CODE, lock=True)
    order = _locked_order(organization, order_id, writer, allow_unassigned_master=True)
    workspace = ExperimentalRepairWorkspace.objects.filter(organization=organization, order=order).first()
    if workspace is None:
        raise Http404
    try:
        key = UUID(str(operation_key))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError('Укажите корректный ключ предоплаты.')
    agreed = _amount(agreed_amount, positive=True, max_digits=12)
    payment_amount = _amount(amount, positive=True, max_digits=12)
    note = (note or '').strip()
    if not confirmed or not note or len(note) > 450:
        raise ValidationError('Подтвердите согласование с клиентом и укажите его основание.')
    payload = [organization.pk, workspace.pk, user.pk, str(agreed), str(payment_amount), payment_method, note, True]
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    previous = RepairAdvanceOperation.objects.filter(organization=organization, operation_key=key).first()
    if previous:
        if previous.request_digest != digest or previous.workspace_id != workspace.pk:
            raise WorkConflict('Ключ предоплаты уже использован с другими данными.')
        return previous.payment, False
    _clean_order(order)
    if order.status not in (CRMOrder.Status.ACCEPTED, CRMOrder.Status.DIAGNOSTIC, CRMOrder.Status.REPAIR, CRMOrder.Status.WAITING_PART):
        raise ValidationError('Предоплата недоступна на этом этапе ремонта.')
    if order.agreed_price and order.agreed_price != agreed:
        raise ValidationError('Согласованную стоимость нельзя менять после предоплаты без отдельной корректировки.')
    total = sum((work.total for work in workspace.works.filter(state=RepairWork.State.ACTIVE)), Decimal('0.00'))
    if total > agreed or order.paid_amount + payment_amount > agreed:
        raise ValidationError('Работы или предоплата превышают согласованную сумму. Требуется отдельная корректировка или возврат.')
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('tehsfera.repair_completion', 'allow', true)")
        if not order.agreed_price:
            change_agreed_price(organization=organization, user=user, member=member, order_id=order.pk,
                expected_price='0', new_price=str(agreed), reason=note,
                operation_key=make_price_operation_key(organization=organization, order_id=order.pk),
                scope_approval=order.work_policy_version == 2)
        payment, _ = accept_customer_payment(organization=organization, user=user, member=member,
            order_id=order.pk, amount=str(payment_amount), payment_method=payment_method,
            comment=f'Предоплата. {note}', operation_key=make_payment_operation_key(organization=organization, order_id=order.pk), advance=True)
        RepairAdvanceOperation.objects.create(organization=organization, workspace=workspace, payment=payment,
            author=user, operation_key=key, request_digest=digest, agreed_amount=agreed)
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('tehsfera.repair_completion', '', true)")
    return payment, True
