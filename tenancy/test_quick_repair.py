from datetime import timedelta
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch
from django.test import TestCase, Client
from django.db import IntegrityError, transaction
from django.utils import timezone
from crm.models import CRMOrder, CRMClient, CRMDevice, CRMCustomerPayment, CRMEvent
from finance.models import RepairFinance, PayrollPeriod, PayrollCalculation, PayrollRepairSnapshot, PartItem, IssuedPriceCorrection
from finance.services import payroll_preview
from tenancy.test_react_orders import ReactRepairOrderTests
from tenancy.finance_services import close_tenant_payroll
from tenancy.issued_price_services import correct_issued_price
from tenancy.annulment_services import annul_order


class QuickRepairTests(TestCase):
    setUpTestData=classmethod(ReactRepairOrderTests.setUpTestData.__func__)
    account=staticmethod(ReactRepairOrderTests.account)
    route=ReactRepairOrderTests.route
    def setUp(self):
        self.client.force_login(self.owner)
        self.employee=self.master_member.employee
        self.employee.default_percent=70;self.employee.save()
        self.day=timezone.localdate()

    def payload(self,**changes):
        options=self.client.get(self.route('repair_react_quick_options'))
        self.assertEqual(options.status_code,200,options.content)
        return {'token':options.json()['token'],'work':'Замена контроллера питания','service_name':'Сервис-партнёр',
            'price':'200.00','cost':'60.00','performer':str(self.master_member.pk),'date':str(self.day),'paid':'',**changes}

    def create(self,**changes):
        data=self.payload(**changes)
        response=self.client.post(self.route('repair_react_quick_create'),data)
        self.assertEqual(response.status_code,201,response.content)
        return CRMOrder.objects.get(pk=response.json()['id']),data

    def test_owner_creation_no_fake_entities_manual_cost_once_and_payroll(self):
        counts=(CRMClient.objects.count(),CRMDevice.objects.count(),PartItem.objects.count())
        order,_=self.create()
        self.assertEqual((CRMClient.objects.count(),CRMDevice.objects.count(),PartItem.objects.count()),counts)
        self.assertTrue(order.is_quick);self.assertIsNone(order.client_id);self.assertIsNone(order.device_id)
        self.assertEqual(order.status,'issued');self.assertEqual(order.warranty_days,0);self.assertIsNone(order.warranty_started_at)
        repair=order.finance_repair
        self.assertEqual((repair.revenue,repair.part_cost,repair.manual_part_cost,repair.master_salary),(200,60,60,98))
        repair.recalculate_part_cost();repair.refresh_from_db();self.assertEqual(repair.part_cost,60)
        period=PayrollPeriod.objects.create(organization=self.organization,start_date=self.day,end_date=self.day)
        self.assertEqual(payroll_preview(period,self.employee)['salary_amount'],Decimal('98'))
        self.assertEqual(CRMCustomerPayment.objects.filter(order=order).count(),0)
        self.assertEqual(order.events.filter(event_type=CRMEvent.Type.CREATED,author=self.owner).count(),1)

    def test_master_creation_zero_cost_and_owner_zero_salary(self):
        self.client.force_login(self.master)
        options=self.client.get(self.route('repair_react_quick_options')).json()
        self.assertEqual(options['performer'],self.master_member.pk)
        order,_=self.create(cost='0',paid='on')
        self.assertEqual(order.finance_repair.master_salary,140)
        self.assertEqual(order.paid_amount,200)
        self.client.force_login(self.owner)
        owner_order,_=self.create(performer=str(self.owner_member.pk))
        self.assertTrue(owner_order.finance_repair.employee.is_owner)
        self.assertEqual(owner_order.finance_repair.master_salary,0)

    def test_real_payment_and_idempotency(self):
        order,data=self.create(paid='on')
        payment=CRMCustomerPayment.objects.get(order=order)
        self.assertEqual(payment.amount,200)
        self.assertEqual(timezone.localdate(payment.received_at),self.day)
        replay=self.client.post(self.route('repair_react_quick_create'),data)
        self.assertEqual(replay.status_code,200,replay.content)
        self.assertEqual(CRMOrder.objects.count(),1);self.assertEqual(RepairFinance.objects.count(),1)
        self.assertEqual(CRMCustomerPayment.objects.count(),1)
        self.assertEqual(self.client.post(self.route('repair_react_quick_create'),{**data,'price':'250'}).status_code,409)

    def test_list_detail_filter_analytics_and_master_finance_permissions(self):
        order,_=self.create()
        listing=self.client.get(self.route('repair_react_orders_api'),{'kind':'quick'}).json()
        self.assertEqual([row['id'] for row in listing['orders']],[order.pk])
        self.assertTrue(listing['orders'][0]['is_quick'])
        self.assertEqual(self.client.get(self.route('repair_react_orders_api'),{'kind':'normal'}).json()['orders'],[])
        detail=self.client.get(self.route('repair_react_order_detail_api',pk=order.pk))
        self.assertEqual(detail.status_code,200,detail.content)
        self.assertTrue(detail.json()['is_quick'])
        self.assertIsNone(detail.json()['document_urls']['receipt'])
        self.assertIsNone(detail.json()['warranty_url'])
        self.assertTrue(detail.json()['actions']['payment']['can_accept'])
        from crm.analytics import build_analytics
        analytics=build_analytics(self.day,self.day,organization=self.organization)
        self.assertTrue(analytics)
        from finance.services import financial_summary
        summary=financial_summary(self.day,self.day,organization=self.organization)
        self.assertEqual(summary['revenue'],200)
        self.client.force_login(self.master)
        self.assertEqual(self.client.get(self.route('repair_react_order_detail_api',pk=order.pk)).status_code,200)
        self.assertEqual(self.client.get(self.route('repair_react_finance_api')).status_code,403)
        self.assertEqual(self.client.get(self.route('repair_react_payroll_periods_api')).status_code,403)
        with self.assertRaises(Exception) as context:
            correct_issued_price(organization=self.organization,user=self.master,member=self.master_member,pk=order.pk,new_price=300,expected_price=200,reason='test',operation_key=uuid4())
        from django.core.exceptions import PermissionDenied
        self.assertIsInstance(context.exception,PermissionDenied)

    def test_closed_snapshots_price_correction_and_annulment(self):
        order,_=self.create(paid='on')
        source=PayrollPeriod.objects.create(organization=self.organization,start_date=self.day,end_date=self.day)
        close_tenant_payroll(organization=self.organization,user=self.owner,member=self.owner_member,period_id=source.pk)
        before=list(PayrollCalculation.objects.filter(period=source).values())
        snapshots=list(PayrollRepairSnapshot.objects.filter(calculation__period=source).values())
        target=PayrollPeriod.objects.create(organization=self.organization,start_date=self.day+timedelta(days=1),end_date=self.day+timedelta(days=14))
        self.employee.default_percent=20;self.employee.save()
        correct_issued_price(organization=self.organization,user=self.owner,member=self.owner_member,pk=order.pk,new_price=250,expected_price=200,reason='Цена исправлена',operation_key=uuid4())
        self.assertEqual(IssuedPriceCorrection.objects.get(order=order).salary_delta,35)
        annul_order(organization=self.organization,user=self.owner,member=self.owner_member,pk=order.pk,reason='Ошибка',return_parts=False,operation_key=uuid4(),confirmed=True)
        self.assertEqual(sum(IssuedPriceCorrection.objects.filter(order=order).values_list('salary_delta',flat=True)),-98)
        self.assertEqual(before,list(PayrollCalculation.objects.filter(period=source).values()))
        self.assertEqual(snapshots,list(PayrollRepairSnapshot.objects.filter(calculation__period=source).values()))
        self.assertEqual(CRMCustomerPayment.objects.get(order=order).amount,200)
        self.assertEqual(payroll_preview(target,self.employee)['salary_adjustment'],-98)

    def test_unpaid_quick_repair_can_receive_real_payment_later(self):
        order,_=self.create()
        from tenancy.payment_services import accept_customer_payment, make_payment_operation_key
        payment,created=accept_customer_payment(organization=self.organization,user=self.owner,member=self.owner_member,
            order_id=order.pk,amount='200',payment_method='card',comment='Поздняя оплата',
            operation_key=make_payment_operation_key(organization=self.organization,order_id=order.pk))
        self.assertTrue(created);self.assertEqual(payment.payment_method,'card')
        order.refresh_from_db();self.assertEqual(order.paid_amount,200)
        self.assertEqual(order.finance_repair.revenue,200)
        self.assertEqual(RepairFinance.objects.count(),1)

    def test_edit_price_existing_form_and_zero_price_payment(self):
        order,_=self.create()
        response=self.client.post(self.route('order_edit',pk=order.pk),{
            'issue_description':order.issue_description,'internal_note':'Проверка',
            'correction_price':'250','expected_price':'200','correction_reason':'Уточнение суммы',
            'operation_key':str(uuid4())},HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code,200,response.content)
        order.refresh_from_db();self.assertEqual(order.final_price,250)
        self.assertEqual(order.finance_repair.revenue,250)
        self.assertEqual(order.internal_note,'Проверка')
        zero,_=self.create(price='0',cost='0',paid='on')
        self.assertFalse(CRMCustomerPayment.objects.filter(order=zero).exists())

    def test_cashless_creation_has_no_status_notifications_or_printing(self):
        with patch('notify_tg.services.notify_order_status') as notify:
            with self.captureOnCommitCallbacks(execute=True):
                order,_=self.create(paid='on',payment_method='card')
            notify.assert_not_called()
        self.assertEqual(CRMCustomerPayment.objects.get(order=order).payment_method,'card')
        self.assertIsNone(order.warranty_started_at)

    def test_validation_csrf_tenant_and_atomic_rollback(self):
        data=self.payload()
        csrf=Client(enforce_csrf_checks=True);csrf.force_login(self.owner)
        self.assertEqual(csrf.post(self.route('repair_react_quick_create'),data).status_code,403)
        self.assertEqual(self.client.post(self.route('repair_react_quick_create'),{**data,'price':'-1'}).status_code,400)
        self.assertEqual(self.client.post(self.route('repair_react_quick_create'),{**data,'cost':'NaN'}).status_code,400)
        self.assertEqual(self.client.post(self.route('repair_react_quick_create',organization=self.other),data).status_code,404)
        with patch.object(RepairFinance.objects,'create',side_effect=RuntimeError('test rollback')):
            with self.assertRaises(RuntimeError): self.client.post(self.route('repair_react_quick_create'),data)
        self.assertEqual(CRMOrder.objects.count(),0);self.assertEqual(CRMClient.objects.count(),0)
        self.assertEqual(CRMEvent.objects.count(),0)
        PayrollPeriod.objects.create(organization=self.organization,start_date=self.day,end_date=self.day,status='closed')
        self.assertEqual(self.client.post(self.route('repair_react_quick_create'),data).status_code,409)


from django.test import TransactionTestCase
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import connections


class QuickRepairConcurrencyTests(TransactionTestCase):
    account=staticmethod(ReactRepairOrderTests.account)
    route=ReactRepairOrderTests.route
    def setUp(self):
        ReactRepairOrderTests.setUpTestData.__func__(type(self))
        self.client.force_login(self.owner)

    def test_simultaneous_same_post_creates_one_finance_record(self):
        options=self.client.get(self.route('repair_react_quick_options')).json()
        payload={'token':options['token'],'work':'Concurrent quick repair','price':'200','cost':'60',
            'performer':str(self.master_member.pk),'date':options['today'],'paid':'on'}
        url=self.route('repair_react_quick_create');barrier=Barrier(2)
        cookies=self.client.cookies.copy()
        def submit():
            connections.close_all()
            try:
                client=Client();client.cookies=cookies.copy();barrier.wait(timeout=10)
                response=client.post(url,payload)
                return response.status_code,response.json()
            finally: connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:submit(),range(2)))
        self.assertEqual(sorted(status for status,_ in results),[200,201],results)
        self.assertEqual(results[0][1]['id'],results[1][1]['id'])
        self.assertEqual(CRMOrder.objects.count(),1)
        self.assertEqual(RepairFinance.objects.count(),1)
        self.assertEqual(CRMCustomerPayment.objects.count(),1)

    def test_creation_and_period_edit_use_consistent_lock_order(self):
        from tenancy.payroll_period_services import change_period
        options=self.client.get(self.route('repair_react_quick_options')).json()
        day=timezone.localdate()
        period=PayrollPeriod.objects.create(organization=self.organization,start_date=day,end_date=day+timedelta(days=7))
        barrier=Barrier(2);cookies=self.client.cookies.copy();url=self.route('repair_react_quick_create')
        payload={'token':options['token'],'work':'Parallel period edit','price':'200','cost':'0',
            'performer':str(self.master_member.pk),'date':options['today'],'paid':''}
        def create():
            connections.close_all()
            try:
                client=Client();client.cookies=cookies.copy();barrier.wait(timeout=10)
                response=client.post(url,payload);return response.status_code
            finally:connections.close_all()
        def edit():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                change_period(organization=self.organization,user=self.owner,member=self.owner_member,pk=period.pk,
                    start=str(day),end=str(day+timedelta(days=14)),expected_start=str(day),
                    expected_end=str(day+timedelta(days=7)),operation_key=uuid4())
                return 200
            finally:connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(create);second=pool.submit(edit)
            self.assertEqual(first.result(timeout=20),201)
            self.assertEqual(second.result(timeout=20),200)
        self.assertEqual(CRMOrder.objects.count(),1)
        period.refresh_from_db();self.assertEqual(period.end_date,day+timedelta(days=14))
