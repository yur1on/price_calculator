from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import QueryDict
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from django.db import close_old_connections, connections
from accounts.models import AccountProfile
from accounts.services import approve_master
from crm.tests.test_crm import CRMBase
from crm.completion import make_token, complete_repair
from crm.models import CRMOrder, CRMWorkItem, CRMEvent, CRMOrderExternalPart, CRMClient, CRMDevice
from crm.services import install_part, save_external_part
from finance.models import PartCatalog, Supplier, StockReceipt, PartItem, RepairFinance, RepairPart, Expense, Employee

class CompletionHelpers:
    def initialize(self):
        self.repair = self.order(status='repair', agreed_price=250)
        supplier=Supplier.objects.create(name='Completion QA')
        part=PartCatalog.objects.create(name='Дисплей QA')
        self.receipt=StockReceipt.objects.create(date=timezone.localdate(),supplier=supplier,part=part,quantity=2,unit_cost=60)
        self.item=self.receipt.items.order_by('pk').first()

    def payload(self, *, stock=False, external=False, no_parts=True):
        self.repair.refresh_from_db()
        rows=list(self.repair.work_items.all())
        data={'token':make_token(self.repair,self.user),'works-TOTAL_FORMS':str(len(rows) or 1),'works-INITIAL_FORMS':str(len(rows)),'works-MIN_NUM_FORMS':'1','works-MAX_NUM_FORMS':'50',
              'external-TOTAL_FORMS':'1' if external else '0','external-INITIAL_FORMS':'0','stock-TOTAL_FORMS':'1' if stock else '0','stock-INITIAL_FORMS':'0'}
        for i,row in enumerate(rows or [None]):
            data.update({f'works-{i}-id':str(row.pk) if row else '',f'works-{i}-name':row.name if row else 'Замена дисплея',f'works-{i}-quantity':str(row.quantity) if row else '1',f'works-{i}-unit_price':str(row.unit_price) if row else '100',f'works-{i}-comment':row.comment if row else '',f'works-{i}-template':''})
        if stock:data.update({'stock-0-part_item':str(self.item.pk),'stock-0-display_name':'Дисплей QA'})
        if external:data.update({'external-0-name':'Клей QA','external-0-cost':'25','external-0-part_id':''})
        if no_parts:data['no_parts']='on'
        return data

    def endpoint(self):return reverse('crm:order_complete',args=[self.repair.pk])

class CompletionTests(CompletionHelpers, CRMBase):
    def setUp(self):super().setUp();self.initialize()

    def test_status_opens_modal_without_changes(self):
        before=(CRMWorkItem.objects.count(),RepairFinance.objects.count(),CRMEvent.objects.count())
        response=self.client.post(reverse('crm:order_status',args=[self.repair.pk]),{'status':'ready'},HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code,200);self.assertEqual(response['HX-Retarget'],'#crm-completion-host')
        self.assertContains(response,'Завершение ремонта');self.repair.refresh_from_db();self.assertEqual(self.repair.status,'repair')
        self.assertEqual(before,(CRMWorkItem.objects.count(),RepairFinance.objects.count(),CRMEvent.objects.count()))
        self.item.refresh_from_db();self.assertEqual(self.item.status,'in_stock')

    def test_no_parts_confirm_and_duplicate_replay(self):
        data=self.payload()
        with patch('crm.services._notify_order_status_safely') as notify:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)
                self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)
            notify.assert_called_once()
        self.repair.refresh_from_db();self.assertEqual(self.repair.status,'ready');self.assertEqual(self.repair.work_items.count(),1)
        self.assertEqual(self.repair.events.filter(operation_key__isnull=False).count(),1)
        event=self.repair.events.get(operation_key__isnull=False)
        self.assertNotContains(self.client.get(reverse('crm:order_detail',args=[self.repair.pk])),event.new_value)
        self.assertEqual(RepairFinance.objects.count(),0)

    def test_mixed_parts_use_existing_finance_and_no_extra_expense(self):
        expenses=Expense.objects.count();data=self.payload(stock=True,external=True,no_parts=False)
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)
        self.repair.refresh_from_db();finance=self.repair.finance_repair
        self.assertEqual(finance.part_cost,Decimal('85'));self.assertEqual(finance.master_salary,Decimal('57.75'))
        self.assertEqual(finance.repair_margin,Decimal('165'));self.assertEqual(finance.workshop_profit,Decimal('107.25'))
        self.assertEqual(self.repair.agreed_price,250);self.item.refresh_from_db();self.assertEqual(self.item.status,'installed')
        self.assertEqual(Expense.objects.count(),expenses);self.assertEqual(self.repair.external_parts.count(),1)
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)
        self.assertEqual(RepairPart.objects.count(),1);self.assertEqual(self.repair.external_parts.count(),1)

    def test_error_rolls_back_everything_and_keeps_input_and_notifications(self):
        data=self.payload(stock=True,external=True,no_parts=False)
        with patch('crm.completion.save_external_part',side_effect=RuntimeError('test rollback')),patch('crm.services._notify_order_status_safely') as notify:
            with self.captureOnCommitCallbacks(execute=True):response=self.client.post(self.endpoint(),data,HTTP_HX_REQUEST='true')
            notify.assert_not_called()
        self.assertEqual(response.status_code,422);self.assertContains(response,'Замена дисплея',status_code=422);self.assertContains(response,'Клей QA',status_code=422)
        self.repair.refresh_from_db();self.item.refresh_from_db()
        self.assertEqual(self.repair.status,'repair');self.assertIsNone(self.repair.finance_repair_id)
        self.assertFalse(self.repair.work_items.exists());self.assertEqual(self.item.status,'in_stock')
        self.assertEqual(RepairPart.objects.count(),0);self.assertEqual(RepairFinance.objects.count(),0);self.assertEqual(CRMEvent.objects.count(),0)
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)

    def test_failure_after_status_change_rolls_back_notification_and_stock(self):
        from crm.services import add_event as original_event
        def fail_final(order, event_type, description, *args, **kwargs):
            if description == 'Завершение ремонта подтверждено.':
                raise RuntimeError('failure after ready transition')
            return original_event(order,event_type,description,*args,**kwargs)
        with patch('crm.completion.add_event',side_effect=fail_final),patch('crm.services._notify_order_status_safely') as notify:
            with self.captureOnCommitCallbacks(execute=True):
                response=self.client.post(self.endpoint(),self.payload(stock=True,external=True,no_parts=False))
            notify.assert_not_called()
        self.assertEqual(response.status_code,422)
        self.repair.refresh_from_db();self.item.refresh_from_db()
        self.assertEqual(self.repair.status,'repair');self.assertIsNone(self.repair.ready_at)
        self.assertFalse(self.repair.work_items.exists());self.assertFalse(self.repair.external_parts.exists())
        self.assertEqual(self.item.status,'in_stock');self.assertEqual(RepairFinance.objects.count(),0)
        self.assertEqual(CRMEvent.objects.count(),0)

    def test_missing_no_parts_and_unavailable_stock_do_not_save(self):
        data=self.payload(no_parts=False)
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,422)
        self.assertFalse(self.repair.work_items.exists())
        data=self.payload(stock=True,no_parts=False);PartItem.objects.filter(pk=self.item.pk).update(status='installed')
        response=self.client.post(self.endpoint(),data)
        self.assertEqual(response.status_code,422);self.assertContains(response,'Дисплей QA',status_code=422);self.assertFalse(self.repair.work_items.exists())

    def test_existing_rows_updated_without_duplication(self):
        work=CRMWorkItem.objects.create(order=self.repair,name='Existing',quantity=1,unit_price=80)
        external=save_external_part(self.repair,author=self.user,name='Existing part',cost=10)
        data=self.payload(no_parts=False)
        data.update({'external-TOTAL_FORMS':'1','external-INITIAL_FORMS':'1','external-0-part_id':str(external.pk),'external-0-name':external.name,'external-0-cost':'12','works-0-name':'Changed'})
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)
        work.refresh_from_db();external.refresh_from_db();self.repair.refresh_from_db()
        self.assertEqual(work.name,'Changed');self.assertEqual(external.cost,12);self.assertEqual(self.repair.work_items.count(),1);self.assertEqual(self.repair.external_parts.count(),1)

    def test_deletion_and_stock_return_happen_only_at_confirmation(self):
        usage=install_part(self.repair,self.item.pk,self.user)
        one=CRMWorkItem.objects.create(order=self.repair,name='Remove',quantity=1,unit_price=20)
        two=CRMWorkItem.objects.create(order=self.repair,name='Keep',quantity=1,unit_price=30)
        external=save_external_part(self.repair,author=self.user,name='Remove part',cost=10)
        data=self.payload(no_parts=True);data.update({'works-0-DELETE':'on','external-TOTAL_FORMS':'1','external-INITIAL_FORMS':'1','external-0-part_id':str(external.pk),'external-0-name':external.name,'external-0-cost':'10','external-0-DELETE':'on','remove_stock':str(usage.pk)})
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,302)
        self.assertFalse(CRMWorkItem.objects.filter(pk=one.pk).exists());self.assertTrue(CRMWorkItem.objects.filter(pk=two.pk).exists())
        self.item.refresh_from_db();self.assertEqual(self.item.status,'in_stock');external.refresh_from_db();self.assertFalse(external.is_active)
        self.repair.refresh_from_db();self.assertEqual(self.repair.finance_repair.part_cost,0)

    def test_filled_repair_uses_normal_transition(self):
        CRMWorkItem.objects.create(order=self.repair,name='Existing',quantity=1,unit_price=100)
        response=self.client.post(reverse('crm:order_status',args=[self.repair.pk]),{'status':'ready'},HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code,200);self.assertNotIn('HX-Retarget',response)
        self.assertNotContains(response,'data-completion-dialog');self.repair.refresh_from_db();self.assertEqual(self.repair.status,'ready')

    def test_stale_token_and_foreign_row_rejected(self):
        data=self.payload();CRMWorkItem.objects.create(order=self.repair,name='Concurrent',quantity=1,unit_price=10)
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,422)
        data=self.payload();data['works-INITIAL_FORMS']='0'
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,422)
        self.assertEqual(self.repair.work_items.count(),1)

    def test_master_permissions_and_financial_privacy(self):
        user=get_user_model().objects.create_user('completion-master',password='test')
        profile=AccountProfile.objects.create(user=user,role=AccountProfile.Role.MASTER,approval_status=AccountProfile.Approval.PENDING)
        employee=approve_master(profile);self.repair.employee=employee;self.repair.save()
        self.user=user;self.client.force_login(user)
        response=self.client.get(self.endpoint());self.assertEqual(response.status_code,200)
        self.assertNotContains(response,'Себестоимость деталей</span>');self.assertNotContains(response,'Прибыль мастерской')
        self.assertEqual(self.client.post(self.endpoint(),self.payload()).status_code,302)

    def test_no_rights_and_token_reuse_by_another_user(self):
        data=self.payload();other=get_user_model().objects.create_superuser('other-owner','other@example.invalid','test')
        self.client.force_login(other);self.assertEqual(self.client.post(self.endpoint(),data).status_code,403)
        ordinary=get_user_model().objects.create_user('no-rights',password='test');self.client.force_login(ordinary)
        self.assertEqual(self.client.get(self.endpoint()).status_code,403)

    def test_closed_period_cost_cannot_be_changed(self):
        from finance.models import PayrollPeriod
        save_external_part(self.repair,author=self.user,name='Locked cost',cost=10)
        self.repair.refresh_from_db();day=self.repair.finance_repair.date
        PayrollPeriod.objects.create(organization_id=self.repair.organization_id,start_date=day,end_date=day,status='closed')
        part=self.repair.external_parts.get()
        data=self.payload(no_parts=False)
        data.update({'external-TOTAL_FORMS':'1','external-INITIAL_FORMS':'1','external-0-part_id':str(part.pk),'external-0-name':part.name,'external-0-cost':'20'})
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,422)
        part.refresh_from_db();self.assertEqual(part.cost,10);self.assertFalse(self.repair.work_items.exists())

    def test_blank_or_duplicate_stock_rows_rejected(self):
        data=self.payload();data['works-0-name']=''
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,422)
        data=self.payload(stock=True,no_parts=False);data.update({'stock-TOTAL_FORMS':'2','stock-1-part_item':str(self.item.pk),'stock-1-display_name':'Duplicate'})
        self.assertEqual(self.client.post(self.endpoint(),data).status_code,422)
        self.assertFalse(self.repair.work_items.exists());self.item.refresh_from_db();self.assertEqual(self.item.status,'in_stock')

    def test_admin_totals_and_work_queue_modal(self):
        user=get_user_model().objects.create_superuser('completion-owner','owner@example.invalid','test');self.client.force_login(user)
        response=self.client.get(self.endpoint());self.assertContains(response,'Себестоимость деталей')
        response=self.client.post(reverse('crm:work_queue_status',args=[self.repair.pk]),{'status':'ready'},HTTP_HX_REQUEST='true')
        self.assertEqual(response.status_code,200);self.assertContains(response,'Завершение ремонта')

class CompletionConcurrencyTests(CompletionHelpers, TransactionTestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_superuser('completion-concurrent','concurrent@example.invalid','test')
        self.employee=Employee.objects.create(name='Concurrent master',default_percent=35)
        self.customer=CRMClient.objects.create(name='Concurrent client',phone='80290001122')
        self.device=CRMDevice.objects.create(client=self.customer,device_type='Телефон',brand='QA',model='Concurrent')
    order=CRMBase.order
    def test_concurrent_repeat_saves_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.initialize();payload=self.payload(stock=True,external=True,no_parts=False)
        data=QueryDict('',mutable=True);data.update(payload);barrier=Barrier(2)
        def worker():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return complete_repair(self.repair.pk,self.user,data).pk
            finally:connections.close_all()
        with patch('crm.services._notify_order_status_safely') as notify:
            with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:worker(),range(2)))
            self.assertEqual(results,[self.repair.pk,self.repair.pk]);notify.assert_called_once()
        self.assertEqual(self.repair.work_items.count(),1);self.assertEqual(self.repair.external_parts.count(),1);self.assertEqual(RepairPart.objects.count(),1)
