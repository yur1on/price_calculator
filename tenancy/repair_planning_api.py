"""React projections over the original booking and capacity mechanisms."""
import json
from datetime import timedelta
from types import SimpleNamespace
from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.http import JsonResponse, Http404
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from crm.forms import WorkshopDayCapacityForm
from crm.models import CRMOrder, CRMEvent
from repairs.models import Appointment, WorkingHour, WorkshopDayCapacity
from repairs.booking_capacity import (appointment_workload, project_load, defaults, ACTIVE_ORDER_STATUSES,
    PAUSED_ORDER_STATUSES, PHYSICAL_ORDER_STATUSES)
from .models import Organization
from .repair_react_views import _repair_context
from . import repair_intake_api


def access(request):
    if not _repair_context(request)['planning_links']:
        raise PermissionDenied


def appointment_rows(request):
    return Appointment.objects.filter(organization=request.organization).select_related(
        'phone_model__brand', 'repair_type', 'crm_order').prefetch_related('items__repair_type')


def item(row, slug):
    order = getattr(row, 'crm_order', None)
    return {'id': row.pk, 'start': timezone.localtime(row.start).isoformat(),
        'end': timezone.localtime(row.end).isoformat(), 'client': row.customer_name,
        'phone': row.customer_phone, 'device': str(row.phone_model), 'services': row.services_display,
        'price': str(row.price_final), 'status': row.status,
        'status_label': 'Принята в ремонт' if order else row.get_status_display(),
        'minutes': appointment_workload(row), 'created_at': timezone.localtime(row.created_at).isoformat(),
        'order_url': reverse('tenant_crm:repair_react_order_detail', kwargs={'slug': slug, 'pk': order.pk}) if order and order.organization_id == row.organization_id else None,
        'can_accept': not order and row.status in ('new', 'confirmed'),
        'can_no_show': not order and row.status in ('new', 'confirmed') and row.start < timezone.now()}


@require_GET
def appointments(request, slug):
    access(request)
    from django.core.paginator import Paginator, InvalidPage
    rows = appointment_rows(request)
    today = timezone.localdate()
    period = request.GET.get('period', 'all')
    if period == 'today': rows = rows.filter(start__date=today)
    elif period == 'tomorrow': rows = rows.filter(start__date=today+timedelta(days=1))
    elif period == 'upcoming': rows = rows.filter(status__in=('new','confirmed'), start__date__gte=today, crm_order__isnull=True)
    elif period == 'past': rows = rows.filter(start__date__lt=today)
    elif period in ('cancelled', 'no_show'): rows = rows.filter(status=period)
    elif period == 'converted': rows = rows.filter(Q(status='done') | Q(crm_order__isnull=False))
    elif period != 'all': return JsonResponse({'error':'Неизвестный период.'}, status=400)
    query = request.GET.get('q','').strip()[:160]
    if query: rows = rows.filter(Q(customer_name__icontains=query) | Q(customer_phone__icontains=query) | Q(phone_model__name__icontains=query) | Q(phone_model__brand__name__icontains=query) | Q(crm_order__number__icontains=query))
    status = request.GET.get('status','')
    if status:
        if status not in dict(Appointment.STATUS_CHOICES): return JsonResponse({'error':'Неизвестный статус.'}, status=400)
        rows = rows.filter(status=status)
    try:
        page = Paginator(rows.order_by('start' if period in ('today','tomorrow','upcoming') else '-start','-pk'), 20).page(request.GET.get('page','1'))
    except (InvalidPage, ValueError): return JsonResponse({'error':'Страница не найдена.'}, status=404)
    active = appointment_rows(request).filter(status__in=('new','confirmed'), crm_order__isnull=True)
    return JsonResponse({'items':[item(row,slug) for row in page], 'statuses':list(Appointment.STATUS_CHOICES),
        'counts':{'today':active.filter(start__date=today).count(), 'tomorrow':active.filter(start__date=today+timedelta(days=1)).count(),
        'waiting':active.filter(start__gte=timezone.now()).count(), 'overdue':active.filter(start__lt=timezone.now()).count()},
        'page':page.number, 'pages':page.paginator.num_pages, 'total':page.paginator.count})


@require_POST
def no_show(request, slug, pk):
    access(request)
    with transaction.atomic():
        row = Appointment.objects.select_for_update().filter(organization=request.organization, pk=pk).first()
        if row is None: raise Http404
        if hasattr(row,'crm_order') or row.status not in ('new','confirmed','no_show'):
            return JsonResponse({'error':'Запись уже обработана. Обновите список.'},status=409)
        if row.start >= timezone.now(): return JsonResponse({'error':'Время приёма ещё не наступило.'},status=400)
        row.status='no_show'; row.save(update_fields=['status'])
    return JsonResponse({'ok':True})


@require_http_methods(['GET','POST'])
def capacity(request, slug):
    access(request)
    from accounts.access import is_tehsfera_admin
    can_edit = is_tehsfera_admin(request.user)
    raw = request.POST.get('date') if request.method == 'POST' else request.GET.get('date')
    try: day = parse_date(raw) if raw else timezone.localdate()
    except ValueError: day = None
    if day is None or day.year < 2 or day.year > 9998:
        return JsonResponse({'error':'Укажите корректную дату.'},status=400)
    if request.method == 'POST':
        if not can_edit: raise PermissionDenied
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=request.organization.pk)
            row = WorkshopDayCapacity.objects.select_for_update().filter(date=day).first()
            if row and row.organization_id != request.organization.pk: raise PermissionDenied
            revision = row.updated_at.isoformat() if row else ''
            if request.POST.get('revision','') != revision:
                return JsonResponse({'error':'Настройки дня изменены другим пользователем. Откройте форму снова.'},status=409)
            form = WorkshopDayCapacityForm(request.POST, instance=row)
            if not form.is_valid(): return JsonResponse({'errors':form.errors.get_json_data()}, status=400)
            value = form.save(commit=False); value.organization=request.organization; value.save()
        return JsonResponse({'ok':True})
    days, orders = planning_forecast(request)
    row = WorkshopDayCapacity.objects.filter(organization=request.organization,date=day).first()
    values = {**defaults(), 'date':day.isoformat(), 'is_closed':False, 'note':'', 'revision':''}
    if row: values.update({key:getattr(row,key) for key in ('capacity_minutes','reserve_minutes','manual_adjustment_minutes','is_closed','note')} | {'revision':row.updated_at.isoformat()})
    return JsonResponse({'days':days,'paused':orders.filter(status__in=PAUSED_ORDER_STATUSES).count(),
        'physical':orders.filter(status__in=PHYSICAL_ORDER_STATUSES).count(), 'can_edit':can_edit,'form':values})


def planning_forecast(request):
    today = timezone.localdate()
    # Reuse the same forecast algorithm with organization-scoped inputs.
    orders = CRMOrder.objects.filter(organization=request.organization, annulment__isnull=True)
    snapshot = SimpleNamespace(weekdays=set(WorkingHour.objects.filter(organization=request.organization).values_list('weekday',flat=True)),
        capacities={row.date:row for row in WorkshopDayCapacity.objects.filter(organization=request.organization,date__range=(today,today+timedelta(days=6)))},
        reserved={}, backlog=int(orders.filter(status__in=ACTIVE_ORDER_STATUSES).aggregate(v=Sum('estimated_work_minutes_snapshot'))['v'] or 0))
    for row in appointment_rows(request).filter(status__in=('new','confirmed'),crm_order__isnull=True,start__date__range=(today,today+timedelta(days=6))):
        date=timezone.localtime(row.start).date(); snapshot.reserved[date]=snapshot.reserved.get(date,0)+appointment_workload(row)
    forecast=project_load(today,7,snapshot=snapshot)
    days=[]
    for date,row in forecast.items():
        days.append({key:value for key,value in row.items() if key != 'override'} | {'percent':round(row['load']*100/row['effective']) if row['effective'] else (100 if row['load'] else 0)})
    return days, orders


@require_GET
def badges(request, slug):
    access(request)
    days, _ = planning_forecast(request)
    count = Appointment.objects.filter(organization=request.organization, status__in=('new','confirmed'),
        crm_order__isnull=True, start__date__gte=timezone.localdate()).count()
    return JsonResponse({'appointments':count, 'capacity_percent':days[0]['percent'], 'date':days[0]['date']})


@require_http_methods(['GET','POST'])
def intake(request, slug, pk):
    access(request)
    # Same lock order as tenant intake: organization first, then booking.
    with transaction.atomic():
        Organization.objects.select_for_update().get(pk=request.organization.pk)
        row=appointment_rows(request).select_for_update(of=('self',)).filter(pk=pk).first()
        if row is None: raise Http404
        if request.method == 'GET':
            if hasattr(row,'crm_order') or row.status not in ('new','confirmed'):
                return JsonResponse({'error':'Запись уже обработана.'},status=409)
            response=repair_intake_api.intake_options(request,slug)
            data=json.loads(response.content)
            token=signing.loads(data['token'],salt=repair_intake_api.TOKEN_SALT)
            data['token']=signing.dumps({**token,'booking':row.pk},salt=repair_intake_api.TOKEN_SALT)
            data['prefill']={'client_name':row.customer_name,'phone':row.customer_phone,
                'device_type':'Телефон' if row.phone_model.category=='phone' else 'Планшет' if row.phone_model.category=='tablet' else 'Часы',
                'brand':row.phone_model.brand.name,'device_model':row.phone_model.name,
                'issue_description':row.services_display,'agreed_price':str(row.price_final),
                'estimated_work_minutes_snapshot':str(appointment_workload(row))}
            return JsonResponse(data)
        try: token=signing.loads(request.POST.get('token',''),salt=repair_intake_api.TOKEN_SALT)
        except signing.BadSignature: return JsonResponse({'error':'Форма устарела.'},status=400)
        if token.get('booking') != row.pk: raise PermissionDenied
        repair_intake_api._intake_access(request)
        try: operation_key=repair_intake_api._verified_token(request.POST.get('token',''),request.organization,request.user)
        except Exception as exc:
            from django.core.exceptions import ValidationError
            if not isinstance(exc,ValidationError): raise
            return JsonResponse({'error':'Форма устарела.'},status=400)
        # intake_create checks the token's organization/user and handles replays.
        if row.status not in ('new','confirmed') and not hasattr(row,'crm_order'):
            return JsonResponse({'error':'Запись уже обработана.'},status=409)
        if hasattr(row,'crm_order'):
            order=row.crm_order
            if CRMEvent.objects.filter(order=order,operation_key=operation_key,event_type=CRMEvent.Type.CREATED).exists():
                return JsonResponse({'id':order.pk,'number':order.number,'created':False,'receipt_print_url':None,
                    'react_url':reverse('tenant_crm:repair_react_order_detail',kwargs={'slug':slug,'pk':order.pk})})
            return JsonResponse({'error':'Запись уже принята в ремонт. Обновите список.'},status=409)
        response=repair_intake_api.intake_create(request,slug)
        if response.status_code in (200,201):
            order=CRMOrder.objects.get(pk=json.loads(response.content)['id'],organization=request.organization)
            if order.source_appointment_id not in (None,row.pk): raise PermissionDenied
            order.source_appointment=row; order.save(update_fields=['source_appointment'])
            row.status='done'; row.save(update_fields=['status'])
        return response
