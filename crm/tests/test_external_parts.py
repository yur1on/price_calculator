from decimal import Decimal
from datetime import date
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model
from crm.tests.test_crm import CRMBase
from crm.models import CRMOrder, CRMOrderExternalPart, CRMEvent
from crm.services import save_external_part, install_part, return_part, sync_finance_repair
from finance.models import PartItem, PartCatalog, Supplier, StockReceipt, Expense, RepairPart, PayrollPeriod

class ExternalPartTests(CRMBase):
    def setUp(self):
        super().setUp()
        self.repair = self.order(agreed_price=Decimal('250'))

    def save_part(self, **kwargs):
        return save_external_part(self.repair, author=self.user, name='Аккумулятор', cost=Decimal('40'), **kwargs)

    def test_create_edit_delete_cost_and_history_without_stock_or_expense(self):
        before = (PartItem.objects.count(), RepairPart.objects.count(), Expense.objects.count())
        part = self.save_part()
        self.repair.refresh_from_db(); finance = self.repair.finance_repair
        self.assertEqual(finance.part_cost, Decimal('40'))
        self.assertEqual(finance.master_salary, Decimal('73.50'))
        self.assertEqual(finance.workshop_profit, Decimal('136.50'))
        save_external_part(self.repair, author=self.user, part_id=part.pk, name='Новый аккумулятор', cost=Decimal('50'))
        finance.refresh_from_db(); self.assertEqual(finance.part_cost, Decimal('50'))
        finance.recalculate_part_cost();finance.refresh_from_db();self.assertEqual(finance.part_cost, Decimal('50'))
        save_external_part(self.repair, author=self.user, part_id=part.pk, remove=True)
        finance.refresh_from_db();self.assertEqual(finance.part_cost, Decimal('0'))
        part.refresh_from_db();self.assertFalse(part.is_active)
        self.assertEqual(CRMEvent.objects.filter(order=self.repair, event_type='part').count(), 3)
        self.assertEqual(before, (PartItem.objects.count(), RepairPart.objects.count(), Expense.objects.count()))

    def test_mixed_stock_and_manual_cost_not_counted_twice(self):
        supplier=Supplier.objects.create(name='QA')
        catalog=PartCatalog.objects.create(name='Дисплей')
        receipt=StockReceipt.objects.create(date=timezone.localdate(), supplier=supplier, part=catalog, quantity=1, unit_cost=85)
        usage=install_part(self.repair, receipt.items.first().pk, self.user)
        self.repair.refresh_from_db();finance=self.repair.finance_repair
        finance.manual_part_cost=Decimal('7');finance.save();finance.recalculate_part_cost()
        self.save_part();finance.refresh_from_db();self.assertEqual(finance.part_cost, Decimal('132'))
        sync_finance_repair(self.repair);finance.refresh_from_db();self.assertEqual(finance.part_cost, Decimal('132'))
        return_part(usage, self.user);finance.refresh_from_db();self.assertEqual(finance.part_cost, Decimal('47'))

    def test_issued_and_canceled_reject_all_changes(self):
        part=self.save_part()
        for status in ('issued', 'canceled'):
            CRMOrder.objects.filter(pk=self.repair.pk).update(status=status)
            with self.assertRaises(ValidationError): self.save_part()
            with self.assertRaises(ValidationError): self.save_part(part_id=part.pk)
            with self.assertRaises(ValidationError): save_external_part(self.repair, author=self.user, part_id=part.pk, remove=True)
        self.assertEqual(CRMOrderExternalPart.objects.get(pk=part.pk).cost, Decimal('40'))

    def test_closed_period_rejects_changes(self):
        part=self.save_part();self.repair.refresh_from_db()
        day=self.repair.finance_repair.date
        PayrollPeriod.objects.create(organization_id=self.repair.organization_id, start_date=day, end_date=day, status='closed')
        with self.assertRaises(ValidationError): self.save_part(part_id=part.pk)
        with self.assertRaises(ValidationError): save_external_part(self.repair, author=self.user, part_id=part.pk, remove=True)

    def test_owner_salary_stays_zero(self):
        self.employee.is_owner=True;self.employee.save()
        self.save_part();self.repair.refresh_from_db()
        self.assertEqual(self.repair.finance_repair.master_salary, 0)

    def test_form_validation_and_permissions(self):
        url=reverse('crm:order_external_part',args=[self.repair.pk])
        for cost in ('-1', 'NaN', 'Infinity', '12.345', '10000000000'):
            self.assertEqual(self.client.post(url, {'name':'QA', 'cost':cost}).status_code,422)
        self.assertEqual(CRMOrderExternalPart.objects.count(),0)
        self.assertEqual(self.client.post(url, {'name':'QA', 'cost':'12.34'}).status_code,302)
        self.assertContains(self.client.get(reverse('crm:order_detail',args=[self.repair.pk])), 'Вне склада')
        stranger=get_user_model().objects.create_user('stranger',password='test')
        self.client.force_login(stranger)
        self.assertEqual(self.client.post(url,{'name':'QA','cost':1}).status_code,403)

    def test_cannot_edit_other_orders_part(self):
        part=self.save_part();other=self.order()
        url=reverse('crm:order_external_part_edit',args=[other.pk,part.pk])
        self.assertEqual(self.client.post(url, {'name':'foreign','cost':1}).status_code,404)
