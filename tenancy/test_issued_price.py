from decimal import Decimal
from datetime import timedelta
from uuid import uuid4
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from django.test import TestCase
from django.test import TransactionTestCase
from crm.models import CRMOrder, CRMCustomerPayment
from finance.models import RepairFinance, PayrollPeriod, PayrollCalculation, PayrollRepairSnapshot, IssuedPriceCorrection, SalaryPayment
from finance.services import payroll_preview, payroll_balance
from tenancy.test_react_orders import ReactRepairOrderTests
from tenancy.issued_price_services import correct_issued_price


class IssuedPriceTests(TestCase):
    setUpTestData = classmethod(ReactRepairOrderTests.setUpTestData.__func__)
    account = staticmethod(ReactRepairOrderTests.account)
    route = ReactRepairOrderTests.route
    intake_payload = ReactRepairOrderTests.intake_payload
    create_order = ReactRepairOrderTests.create_order
    def setUp(self):
        self.client.force_login(self.owner)
        self.order = self.create_order(assignee=self.master_member.pk)
        self.employee = self.master_member.employee
        self.employee.default_percent = Decimal("70")
        self.employee.save()
        self.repair = RepairFinance.objects.create(organization=self.organization, employee=self.employee,
            date=timezone.localdate(), description="Test", revenue=200, part_cost=60, master_percent=20)
        CRMOrder.objects.filter(pk=self.order.pk).update(status="issued", workflow_status=None,
            issued_at=timezone.now(), finance_repair=self.repair, final_price=200)
        self.order.refresh_from_db()

    def change(self, value, expected=200, **kwargs):
        return correct_issued_price(organization=self.organization, user=self.owner, member=self.owner_member,
            pk=self.order.pk, new_price=value, expected_price=expected, reason="Исправление", operation_key=kwargs.get("key", uuid4()))

    def test_open_price_updates_no_payment_and_preserves_issue(self):
        CRMCustomerPayment.objects.create(organization=self.organization, order=self.order, amount=200,
            payment_method="cash", created_by=self.owner, operation_key=uuid4())
        CRMOrder.objects.filter(pk=self.order.pk).update(paid_amount=200)
        issued = self.order.issued_at
        payments = CRMCustomerPayment.objects.filter(order=self.order).count()
        self.change(250)
        self.change(150, expected=250)
        self.repair.refresh_from_db(); self.order.refresh_from_db()
        self.assertEqual(self.repair.revenue, 150)
        self.assertEqual(self.order.issued_at, issued)
        self.assertEqual(self.order.status, "issued")
        self.assertEqual(CRMCustomerPayment.objects.filter(order=self.order).count(), payments)
        from tenancy.payment_services import payment_summary, HISTORY_CODE
        summary = payment_summary(organization=self.organization, user=self.owner, member=self.owner_member,
            order_id=self.order.pk, code=HISTORY_CODE)
        self.assertEqual(summary["overpayment"], Decimal("50"))

    def test_owner_can_submit_existing_edit_form(self):
        response = self.client.post(self.route("order_edit", pk=self.order.pk), {
            "issue_description": self.order.issue_description, "diagnostic_result": "", "internal_note": "",
            "warranty_days": 30, "estimated_work_minutes_snapshot": 60,
            "correction_price": "250", "expected_price": "200", "correction_reason": "Исправление",
            "operation_key": str(uuid4()),
        })
        self.assertEqual(response.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.final_price, 250)

    def test_replay_and_stale_price(self):
        key = uuid4()
        self.change(250, key=key); self.change(250, key=key)
        self.assertEqual(IssuedPriceCorrection.objects.filter(order=self.order).count(), 1)
        with self.assertRaises(ValidationError): self.change(260)

    def test_master_denied(self):
        with self.assertRaises(PermissionDenied):
            correct_issued_price(organization=self.organization, user=self.master, member=self.master_member,
                pk=self.order.pk, new_price=250, expected_price=200, reason="X", operation_key=uuid4())

    def test_owner_repair_has_zero_salary(self):
        self.employee.is_owner = True
        self.employee.save()
        self.change(300)
        self.repair.refresh_from_db()
        self.assertEqual(self.repair.master_salary, 0)

    def test_reason_required_and_form_master_rejects_financial_fields(self):
        with self.assertRaises(ValidationError):
            correct_issued_price(organization=self.organization, user=self.owner, member=self.owner_member,
                pk=self.order.pk, new_price=250, expected_price=200, reason="", operation_key=uuid4())
        self.client.force_login(self.master)
        response = self.client.post(self.route("order_edit", pk=self.order.pk), {"correction_price": "250"})
        self.assertEqual(response.status_code, 403)
        self.repair.refresh_from_db()
        self.assertEqual(self.repair.revenue, 200)

    def test_open_period_uses_existing_formula(self):
        day = timezone.localdate()
        period = PayrollPeriod.objects.create(organization=self.organization, start_date=day, end_date=day)
        self.change(250)
        self.assertEqual(payroll_preview(period, self.employee)["salary_amount"], Decimal("133.00"))

    def test_event_failure_rolls_back_price_and_correction(self):
        with patch("tenancy.issued_price_services.CRMEvent.objects.create", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError): self.change(250)
        self.repair.refresh_from_db(); self.order.refresh_from_db()
        self.assertEqual(self.repair.revenue, 200)
        self.assertEqual(self.order.final_price, 200)
        self.assertFalse(IssuedPriceCorrection.objects.filter(order=self.order).exists())

    def test_closed_uses_historical_percent_and_keeps_snapshot(self):
        day = timezone.localdate()
        period = PayrollPeriod.objects.create(organization=self.organization, start_date=day, end_date=day)
        calc = PayrollCalculation.objects.create(period=period, employee=self.employee, repairs_count=1,
            revenue=200, direct_costs=60, repair_margin=140, distributed_costs=40,
            salary_base=100, percent=30, salary_amount=30)
        PayrollRepairSnapshot.objects.create(calculation=calc, repair=self.repair, repair_date=day,
            description="Snapshot", revenue=200, parts_cost=60, salary_base=140,
            percent=20, salary_amount=28, distributed_cost_share=40, final_salary_amount=30)
        PayrollPeriod.objects.filter(pk=period.pk).update(status="closed")
        with self.assertRaises(ValidationError): self.change(250)
        target = PayrollPeriod.objects.create(organization=self.organization, start_date=day+timedelta(days=1), end_date=day+timedelta(days=7))
        payment = SalaryPayment.objects.create(organization=self.organization, employee=self.employee, date=day, amount=30)
        first = self.change(250)
        second = self.change(230, expected=250)
        self.assertEqual(first.salary_delta, Decimal("15"))
        self.assertEqual(second.salary_delta, Decimal("-6"))
        calc.refresh_from_db()
        self.assertEqual(calc.salary_amount, 30)
        self.assertEqual(calc.percent, 30)
        self.assertEqual(payroll_preview(target, self.employee)["salary_amount"], Decimal("9"))
        self.assertEqual(payroll_balance(self.employee, target)["balance"], Decimal("9"))
        payment.refresh_from_db()
        self.assertEqual(payment.amount, 30)
        self.change(100, expected=230)
        self.assertEqual(payroll_balance(self.employee, target)["balance"], Decimal("-30"))


class ConcurrentIssuedPriceTests(TransactionTestCase):
    account = staticmethod(ReactRepairOrderTests.account)
    route = ReactRepairOrderTests.route
    intake_payload = ReactRepairOrderTests.intake_payload
    create_order = ReactRepairOrderTests.create_order

    def setUp(self):
        ReactRepairOrderTests.setUpTestData.__func__(type(self))
        IssuedPriceTests.setUp(self)

    def test_two_concurrent_edits_only_one_applies(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import connections
        def submit(price):
            try:
                correct_issued_price(organization=self.organization, user=self.owner, member=self.owner_member,
                    pk=self.order.pk, new_price=price, expected_price=200, reason="Concurrent", operation_key=uuid4())
                return "saved"
            except ValidationError:
                return "stale"
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, [250, 300]))
        self.assertCountEqual(results, ["saved", "stale"])
        self.assertEqual(IssuedPriceCorrection.objects.filter(order=self.order).count(), 1)
