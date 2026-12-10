"""Tenant APIs for RepairWork; legacy prototype entry points remain test-only."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods

from .experimental_repair_services import WorkConflict, accept_advance, complete, enroll, listing, mutate


def _fields(request, allowed):
    if set(request.POST) - set(allowed) - {'csrfmiddlewaretoken'}:
        raise PermissionDenied


def _error(exc):
    return JsonResponse({'error': exc.messages[0]}, status=409 if isinstance(exc, WorkConflict) else 400)


@never_cache
@require_POST
def initialize(request, slug, pk):
    _fields(request, set())
    try:
        row = enroll(organization=request.organization, user=request.user, member=request.tenant.member, order_id=pk)
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({'workspace_id': row.pk})


@never_cache
@require_http_methods(['GET', 'POST'])
def works(request, slug, pk):
    kwargs = {'organization': request.organization, 'user': request.user, 'member': request.tenant.member, 'order_id': pk}
    if request.method == 'GET':
        from .order_services import order_visible_to_member
        from .work_services import require_work_writer
        from .models import OrganizationMember
        items = listing(**kwargs)
        row = order_visible_to_member(request.organization, request.user, request.tenant.member, pk)
        try:
            writer = require_work_writer(organization=request.organization, user=request.user, member=request.tenant.member)
            can_manage = writer.role != OrganizationMember.Role.MASTER or writer.employee_id == row['employee_id']
        except PermissionDenied:
            can_manage = False
        try:
            from .price_services import require_price_manager
            from .payment_services import require_payment_permission, ACCEPT_CODE
            require_price_manager(organization=request.organization, user=request.user, member=request.tenant.member)
            require_payment_permission(organization=request.organization, user=request.user, member=request.tenant.member, code=ACCEPT_CODE)
            can_advance = True
        except PermissionDenied:
            can_advance = False
        return JsonResponse({'items': items, 'can_manage': can_manage, 'can_advance': can_advance})
    _fields(request, {'operation_key', 'name', 'quantity', 'unit_price', 'result'})
    try:
        item, changed = mutate(**kwargs, action='create', operation_key=request.POST.get('operation_key'),
                               name=request.POST.get('name'), quantity=request.POST.get('quantity'),
                               unit_price=request.POST.get('unit_price'), result=request.POST.get('result', ''))
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({'item': item, 'changed': changed}, status=201 if changed else 200)


@never_cache
@require_POST
def change(request, slug, pk, work_pk):
    _fields(request, {'operation_key', 'action', 'revision', 'name', 'quantity', 'unit_price', 'result'})
    if request.POST.get('action') not in {'update', 'void'}:
        return JsonResponse({'error': 'Недопустимое действие.'}, status=400)
    try:
        item, changed = mutate(organization=request.organization, user=request.user, member=request.tenant.member,
            order_id=pk, work_id=work_pk, action=request.POST.get('action'), revision=request.POST.get('revision'),
            operation_key=request.POST.get('operation_key'), name=request.POST.get('name'),
            quantity=request.POST.get('quantity'), unit_price=request.POST.get('unit_price'), result=request.POST.get('result', ''))
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({'item': item, 'changed': changed})


@never_cache
@require_http_methods(['GET'])
def screen(request, slug, pk):
    from .experimental_repair_services import _prototype_only
    _prototype_only()
    from django.middleware.csrf import get_token
    from django.shortcuts import render
    from django.urls import reverse
    listing(organization=request.organization, user=request.user, member=request.tenant.member, order_id=pk)
    return render(request, 'tenancy/experimental_repair.html', {
        'works_url': reverse('tenant_crm:experimental_repair_works', kwargs={'slug': slug, 'pk': pk}),
        'detail_url': reverse('tenant_crm:repair_react_order_detail_api', kwargs={'slug': slug, 'pk': pk}),
        'available_url': reverse('tenant_crm:repair_react_order_parts_available_api', kwargs={'slug': slug, 'pk': pk}),
        'finish_url': reverse('tenant_crm:experimental_repair_finish', kwargs={'slug': slug, 'pk': pk}),
        'advance_url': reverse('tenant_crm:experimental_repair_advance', kwargs={'slug': slug, 'pk': pk}),
        'csrf_token': get_token(request),
    })


@never_cache
@require_POST
def finish(request, slug, pk):
    import json
    _fields(request, {'operation_key', 'amount', 'expected_works_total', 'reason', 'result', 'part_ids',
                      'free_confirmed', 'agreement_confirmed', 'manual_parts'})
    try:
        part_ids = json.loads(request.POST.get('part_ids', '[]'))
        changed = complete(request=request, order_id=pk, operation_key=request.POST.get('operation_key'),
                           amount=request.POST.get('amount'), expected_works_total=request.POST.get('expected_works_total'),
                           reason=request.POST.get('reason', ''), manual_parts_payload=request.POST.get('manual_parts'),
                           result=request.POST.get('result', ''), part_ids=part_ids,
                           free_confirmed=request.POST.get('free_confirmed') == '1',
                           agreement_confirmed=request.POST.get('agreement_confirmed') == '1')
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Некорректный список деталей.'}, status=400)
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({'changed': changed})


@never_cache
@require_http_methods(['GET'])
def new_screen(request, slug):
    from django.middleware.csrf import get_token
    from django.shortcuts import render
    from django.urls import reverse
    from .experimental_repair_services import _prototype_only
    from .intake_services import require_intake_create
    _prototype_only()
    require_intake_create(request.organization, request.user, request.tenant.member)
    return render(request, 'tenancy/experimental_repair_intake.html', {
        'api_url': reverse('tenant_crm:repair_intake_options', kwargs={'slug': slug}),
        'create_url': reverse('tenant_crm:experimental_repair_create', kwargs={'slug': slug}),
        'csrf_token': get_token(request),
    })


@never_cache
@require_POST
def create_order(request, slug):
    import json
    from django.db import transaction
    from django.urls import reverse
    from .experimental_repair_services import _prototype_only
    from .models import ExperimentalRepairWorkspace
    from .repair_intake_api import intake_create
    _prototype_only()
    try:
        with transaction.atomic():
            response = intake_create(request, slug)
            if response.status_code not in (200, 201):
                return response
            data = json.loads(response.content)
            existing = ExperimentalRepairWorkspace.objects.filter(organization=request.organization, order_id=data['id']).exists()
            if not data['created'] and not existing:
                raise ValidationError('Ключ приёмки уже использован в другом процессе.')
            if not existing:
                enroll(organization=request.organization, user=request.user, member=request.tenant.member, order_id=data['id'])
            data['react_url'] = reverse('tenant_crm:experimental_repair_screen', kwargs={'slug': slug, 'pk': data['id']})
            return JsonResponse(data, status=response.status_code)
    except ValidationError as exc:
        return JsonResponse({'errors': {'__all__': exc.messages}}, status=400)


@never_cache
@require_POST
def advance(request, slug, pk):
    _fields(request, {'operation_key', 'agreed_amount', 'amount', 'payment_method', 'note', 'confirmed'})
    try:
        payment, changed = accept_advance(request=request, order_id=pk, operation_key=request.POST.get('operation_key'),
            agreed_amount=request.POST.get('agreed_amount'), amount=request.POST.get('amount'),
            payment_method=request.POST.get('payment_method'), note=request.POST.get('note', ''),
            confirmed=request.POST.get('confirmed') == '1')
    except ValidationError as exc:
        return _error(exc)
    return JsonResponse({'id': payment.pk, 'changed': changed})
