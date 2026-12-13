from uuid import uuid4
from unittest.mock import patch
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from crm.models import CRMOrder
from finance.models import OrderAnnulment, IssuedPriceCorrection
from tenancy.test_issued_price import IssuedPriceTests
from tenancy.annulment_services import annul_order
from tenancy.order_services import orders_for_organization


class AnnulmentTests(TestCase):
    setUpTestData = classmethod(IssuedPriceTests.setUpTestData.__func__)
    account = staticmethod(IssuedPriceTests.account)
    route = IssuedPriceTests.route
    intake_payload = IssuedPriceTests.intake_payload
    create_order = IssuedPriceTests.create_order
    setUp = IssuedPriceTests.setUp
    change = IssuedPriceTests.change

    def annul(self, **kwargs):
        return annul_order(organization=self.organization, user=self.owner, member=self.owner_member,
            pk=self.order.pk, reason="Ошибка", return_parts=False, confirmed=True,
            operation_key=kwargs.get("key", uuid4()))

    def test_issued_retains_cost_and_history_and_replays(self):
        key = uuid4()
        number, issued = self.order.number, self.order.issued_at
        self.annul(key=key); self.annul(key=key)
        self.repair.refresh_from_db(); self.order.refresh_from_db()
        self.assertEqual(self.repair.revenue, 0)
        self.assertEqual(self.repair.part_cost, 60)
        self.assertEqual(self.order.number, number)
        self.assertEqual(self.order.issued_at, issued)
        self.assertEqual(OrderAnnulment.objects.filter(order=self.order).count(), 1)
        self.assertEqual(IssuedPriceCorrection.objects.filter(order=self.order).count(), 1)
        self.assertFalse(orders_for_organization(self.organization).filter(pk=self.order.pk).exists())
        self.assertTrue(orders_for_organization(self.organization, include_annulled=True).filter(pk=self.order.pk).exists())
        response = self.client.get(self.route("repair_react_order_detail_api", pk=self.order.pk))
        self.assertEqual(response.status_code, 200)

    def test_prior_price_correction_is_respected(self):
        self.change(250)
        self.annul()
        self.assertEqual(sum(c.margin_delta for c in IssuedPriceCorrection.objects.filter(order=self.order)), -200)

    def test_master_denied_and_failure_atomic(self):
        self.client.force_login(self.master)
        self.assertEqual(self.client.post(self.route("order_annul", pk=self.order.pk), {
            "reason": "X", "parts": "keep", "confirmed": "on", "operation_key": str(uuid4()),
        }).status_code, 403)
        with self.assertRaises(PermissionDenied):
            annul_order(organization=self.organization, user=self.master, member=self.master_member,
                pk=self.order.pk, reason="X", return_parts=False, confirmed=True, operation_key=uuid4())
        with patch("tenancy.annulment_services.OrderAnnulment.objects.create", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError): self.annul()
        self.repair.refresh_from_db()
        self.assertEqual(self.repair.revenue, 200)
        self.assertFalse(IssuedPriceCorrection.objects.filter(order=self.order).exists())

    def test_active_order_without_finance(self):
        order = self.create_order()
        CRMOrder.objects.filter(pk=order.pk).update(paid_amount=50)
        annul_order(organization=self.organization, user=self.owner, member=self.owner_member,
            pk=order.pk, reason="Ошибка", return_parts=False, confirmed=True, operation_key=uuid4())
        self.assertTrue(OrderAnnulment.objects.filter(order=order).exists())
        order.refresh_from_db()
        self.assertEqual(order.amount_due, 0)
        self.assertEqual(order.paid_amount, 50)

    def test_closed_paid_and_previously_corrected_order(self):
        IssuedPriceTests.test_closed_uses_historical_percent_and_keeps_snapshot(self)
        self.annul()
        self.assertEqual(self.order.price_corrections.filter(source_calculation__isnull=False).count(), 4)

    def test_owner_repair_and_payment_preserved(self):
        from crm.models import CRMCustomerPayment
        self.employee.is_owner = True
        self.employee.save()
        payment = CRMCustomerPayment.objects.create(organization=self.organization, order=self.order, amount=200,
            payment_method="cash", created_by=self.owner, operation_key=uuid4())
        CRMOrder.objects.filter(pk=self.order.pk).update(paid_amount=200)
        self.annul()
        self.repair.refresh_from_db(); payment.refresh_from_db(); self.order.refresh_from_db()
        self.assertEqual(self.repair.master_salary, 0)
        self.assertEqual(payment.amount, 200)
        self.assertEqual(self.order.paid_amount - self.order.amount_due, 200)

    def test_return_parts_is_explicit(self):
        from finance.models import Supplier, PartCatalog, StockReceipt, PartItem, RepairPart
        from crm.models import CRMOrderPartUsage
        from django.utils import timezone
        supplier = Supplier.objects.create(organization=self.organization, name="Supplier")
        part = PartCatalog.objects.create(organization=self.organization, name="Part")
        receipt = StockReceipt.objects.create(organization=self.organization, supplier=supplier, part=part,
            date=timezone.localdate(), quantity=1, unit_cost=20)
        item = PartItem.objects.filter(receipt=receipt).first() or PartItem.objects.create(receipt=receipt)
        RepairPart.objects.create(repair=self.repair, part_item=item, cost_used=20, installed_at=timezone.localdate())
        usage = CRMOrderPartUsage.objects.create(order=self.order, part_item=item, finance_repair=self.repair,
            unit_cost_snapshot=20, supplier_name_snapshot="Supplier", installed_by=self.owner)
        annul_order(organization=self.organization, user=self.owner, member=self.owner_member, pk=self.order.pk,
            reason="Ошибка", return_parts=getattr(self, "return_to_stock", True), confirmed=True, operation_key=uuid4())
        item.refresh_from_db(); usage.refresh_from_db(); self.repair.refresh_from_db()
        returned = getattr(self, "return_to_stock", True)
        self.assertEqual(item.status, "in_stock" if returned else "installed")
        self.assertEqual(usage.status, "removed" if returned else "installed")
        self.assertEqual(self.repair.part_cost, 60 if returned else 80)

    def test_used_part_not_returned_stays_written_off(self):
        self.return_to_stock = False
        self.test_return_parts_is_explicit()
