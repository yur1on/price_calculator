"""One atomic shortcut into the existing order, manual-cost and finance ledgers."""
import hashlib
import json
from datetime import datetime, time
from decimal import Decimal
from uuid import uuid4, UUID
from zoneinfo import ZoneInfo
from django import forms
from django.core import signing
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from crm.models import CRMOrder, CRMEvent, CRMWorkItem, CRMCustomerPayment
from finance.models import Employee, RepairFinance, PayrollPeriod
from .models import Organization, OrganizationMember
from .intake_services import require_intake_create
from .manual_part_costs import record_manual_parts
from .payment_services import accept_customer_payment, make_payment_operation_key

SALT='quick-repair-v1'


def require_quick(organization,user,member):
    if organization.business_type != Organization.BusinessType.DEVICE_REPAIR or member.role not in (OrganizationMember.Role.OWNER,OrganizationMember.Role.MASTER):
        raise PermissionDenied
    require_intake_create(organization,user,member)


def candidates(organization):
    return OrganizationMember.objects.filter(organization=organization,status='approved',user__is_active=True,
        must_change_password=False,role__in=('owner','master')).filter(
        Q(role='owner',employee__isnull=True) |
        Q(employee__organization=organization,employee__is_active=True)
    ).select_related('user','employee').order_by('pk')


class QuickForm(forms.Form):
    work=forms.CharField(max_length=2000)
    service_name=forms.CharField(max_length=180,required=False)
    price=forms.DecimalField(max_digits=12,decimal_places=2,min_value=0)
    cost=forms.DecimalField(max_digits=12,decimal_places=2,min_value=0,required=False,initial=0)
    performer=forms.ModelChoiceField(queryset=OrganizationMember.objects.none())
    date=forms.DateField()
    paid=forms.BooleanField(required=False)
    payment_method=forms.ChoiceField(choices=CRMCustomerPayment.Method.choices,required=False)

    def __init__(self,*args,organization,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['performer'].queryset=candidates(organization)
        self.organization=organization

    def clean_date(self):
        day=self.cleaned_data['date']
        if day > timezone.localtime(timezone.now(),ZoneInfo(self.organization.time_zone)).date():
            raise forms.ValidationError('Дата выполнения не может быть в будущем.')
        return day


@require_GET
def options(request,slug):
    require_quick(request.organization,request.user,request.tenant.member)
    rows=list(candidates(request.organization))
    return JsonResponse({'token':signing.dumps({'organization':request.organization.pk,'user':request.user.pk,'key':str(uuid4())},salt=SALT),
        'today':timezone.localtime(timezone.now(),ZoneInfo(request.organization.time_zone)).date().isoformat(),
        'performer':next((row.pk for row in rows if row.user_id==request.user.pk and row.employee_id),None),
        'payment_methods':list(CRMCustomerPayment.Method.choices),
        'performers':[{'id':row.pk,'label':row.employee.name if row.employee else row.user.get_full_name() or row.user.get_username()} for row in rows]})


@transaction.atomic
def create_quick(*,request,form,key):
    org=Organization.objects.select_for_update().get(pk=request.organization.pk)
    actor=OrganizationMember.objects.select_for_update().filter(pk=request.tenant.member.pk,organization=org,user=request.user,status='approved').first()
    if actor is None: raise PermissionDenied
    require_quick(org,request.user,actor)
    data=form.cleaned_data
    digest=hashlib.sha256(json.dumps({**{k:str(v.pk) if k=='performer' else str(v) for k,v in data.items()},
        'actor':request.user.pk},sort_keys=True).encode()).hexdigest()
    prior=CRMOrder.objects.filter(quick_operation_key=key).first()
    if prior:
        if prior.organization_id!=org.pk or prior.quick_payload_hash!=digest:
            raise ValidationError('Этот запрос уже сохранён с другими данными. Откройте форму снова.')
        return prior,False
    periods=list(PayrollPeriod.objects.select_for_update().filter(organization=org).order_by('pk'))
    if any(p.status=='closed' and p.start_date<=data['date']<=p.end_date for p in periods):
        raise ValidationError('Дата относится к закрытому зарплатному периоду. Выберите дату открытого периода.')
    target=candidates(org).select_for_update(of=('self',)).filter(pk=data['performer'].pk).first()
    if not target: raise ValidationError('Исполнитель больше не доступен.')
    if target.role=='owner' and target.employee_id is None:
        target.employee=Employee.objects.create(organization=org,name=(target.user.get_full_name() or target.user.get_username())[:120],is_owner=True,default_percent=0)
        target.save(update_fields=['employee','updated_at'])
    employee=Employee.objects.select_for_update().get(pk=target.employee_id,organization=org,is_active=True)
    if employee.is_owner != (target.role=='owner') or employee.user_id not in (None,target.user_id):
        raise ValidationError('Данные исполнителя требуют сверки.')
    cost=data['cost'] or Decimal('0.00')
    stamp=timezone.make_aware(datetime.combine(data['date'],time(12)),ZoneInfo(org.time_zone))
    order=CRMOrder.objects.create(organization=org,is_quick=True,quick_service_name=data['service_name'],
        quick_operation_key=key,quick_payload_hash=digest,employee=employee,status='ready',
        issue_description=data['work'],diagnostic_result=data['work'],initial_price=data['price'],
        agreed_price=data['price'],final_price=data['price'],accepted_at=stamp,ready_at=stamp,
        warranty_days=0,estimated_work_minutes_snapshot=0)
    CRMWorkItem.objects.create(order=order,name=data['work'][:180],quantity=1,unit_price=data['price'])
    if cost:
        record_manual_parts(order=order,user=request.user,operation_key=key,parts=[{'name':'Ручные затраты быстрого ремонта','cost':str(cost)}])
    repair=RepairFinance.objects.create(organization=org,employee=employee,date=data['date'],
        description=f'{order.number} · {data["work"]}'[:255],revenue=data['price'],part_cost=cost,
        manual_part_cost=cost,master_percent=employee.default_percent,
        comment='Быстрый ремонт' + (f' · {data["service_name"]}' if data['service_name'] else ''))
    if data['paid'] and data['price']>0:
        payment,_=accept_customer_payment(organization=org,user=request.user,member=request.tenant.member,
            order_id=order.pk,amount=str(data['price']),payment_method=data['payment_method'] or 'cash',comment='Оплата быстрого ремонта',
            operation_key=make_payment_operation_key(organization=org,order_id=order.pk))
    CRMOrder.objects.filter(pk=order.pk).update(status='issued',issued_at=stamp,finance_repair=repair)
    CRMEvent.objects.create(order=order,author=request.user,event_type=CRMEvent.Type.CREATED,operation_key=key,
        description=f'Зарегистрирован быстрый ремонт. Выполнен {data["date"]}. Исполнитель: {employee.name}.')
    order.refresh_from_db()
    return order,True


@require_POST
def create(request,slug):
    require_quick(request.organization,request.user,request.tenant.member)
    if set(request.POST)-{'work','service_name','price','cost','performer','date','paid','payment_method','token'} or any(len(request.POST.getlist(k))!=1 for k in request.POST):
        return JsonResponse({'error':'Форма содержит неизвестные или повторяющиеся поля.'},status=400)
    try:
        payload=signing.loads(request.POST.get('token',''),salt=SALT)
        if payload['organization']!=request.organization.pk or payload['user']!=request.user.pk: raise ValueError
        key=UUID(payload['key'])
    except (signing.BadSignature,ValueError,TypeError,KeyError):
        return JsonResponse({'error':'Форма устарела. Откройте её снова.'},status=400)
    form=QuickForm(request.POST,organization=request.organization)
    if not form.is_valid(): return JsonResponse({'errors':form.errors.get_json_data()},status=400)
    try: order,created=create_quick(request=request,form=form,key=key)
    except ValidationError as exc: return JsonResponse({'error':exc.messages[0]},status=409)
    return JsonResponse({'id':order.pk,'number':order.number,'created':created,
        'react_url':reverse('tenant_crm:repair_react_order_detail',kwargs={'slug':slug,'pk':order.pk})},status=201 if created else 200)
