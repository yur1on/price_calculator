from datetime import timedelta
from decimal import Decimal
from uuid import uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone
from finance.models import (PayrollPeriod, PayrollPeriodChange, SalaryPayment, RepairFinance,
    ExpenseCategory, DistributedExpense, IssuedPriceCorrection, PayrollCalculation, PayrollRepairSnapshot)
from finance.services import payroll_preview
from tenancy.test_issued_price import IssuedPriceTests
from tenancy.payroll_period_services import change_period


class PeriodChangesTests(TestCase):
    setUpTestData = classmethod(IssuedPriceTests.setUpTestData.__func__)
    account = staticmethod(IssuedPriceTests.account)
    route = IssuedPriceTests.route
    intake_payload = IssuedPriceTests.intake_payload
    create_order = IssuedPriceTests.create_order

    def setUp(self):
        IssuedPriceTests.setUp(self)
        self.day = timezone.localdate()
        self.period = PayrollPeriod.objects.create(organization=self.organization,
            start_date=self.day-timedelta(days=13), end_date=self.day+timedelta(days=7))

    def call(self, **kwargs):
        values = dict(organization=self.organization, user=self.owner, member=self.owner_member,
            pk=self.period.pk, start=str(self.period.start_date), end=str(self.day),
            expected_start=str(self.period.start_date), expected_end=str(self.period.end_date), operation_key=uuid4())
        values.update(kwargs)
        return change_period(**values)

    def test_shorten_extend_and_keep_outgoing_repairs(self):
        future = RepairFinance.objects.create(organization=self.organization, employee=self.employee,
            date=self.day+timedelta(days=3), description="Later", revenue=100, part_cost=0, master_percent=20)
        self.call()
        self.period.refresh_from_db()
        self.assertEqual(self.period.end_date, self.day)
        self.assertEqual(payroll_preview(self.period, self.employee)["revenue"], 200)
        future.refresh_from_db()
        self.assertEqual(future.date, self.day+timedelta(days=3))
        # Explicitly model a preexisting legacy conflict; new writes reject this state.
        next_period = PayrollPeriod.objects.bulk_create([PayrollPeriod(organization=self.organization, start_date=self.day+timedelta(days=1), end_date=self.day+timedelta(days=7))])[0]
        self.assertEqual(payroll_preview(next_period, self.employee)["revenue"], 100)
        with self.assertRaises(ValidationError): self.call(end=str(self.day+timedelta(days=3)))

    def test_extend_and_overlap_and_closed_and_master_protection(self):
        self.call(end=str(self.day+timedelta(days=14)))
        self.period.refresh_from_db()
        self.assertEqual(self.period.end_date, self.day+timedelta(days=14))
        with self.assertRaises(PermissionDenied): self.call(user=self.master, member=self.master_member)
        PayrollPeriod.objects.filter(pk=self.period.pk).update(status="closed")
        with self.assertRaises(ValidationError): self.call()

    def test_start_requires_no_operations(self):
        with self.assertRaises(ValidationError): self.call(start=str(self.period.start_date+timedelta(days=1)))
        self.period.start_date = self.day+timedelta(days=30)
        self.period.end_date = self.day+timedelta(days=40)
        self.period.save()
        self.call(start=str(self.day+timedelta(days=31)), end=str(self.period.end_date))

    def test_early_close_distributions_advances_and_history_immutable(self):
        category = ExpenseCategory.objects.create(organization=self.organization, name="Tools")
        expense = DistributedExpense.objects.create(organization=self.organization, name="Tools", category=category,
            start_date=self.period.start_date, total_cost=40, periods_count=2)
        expense.employees.add(self.employee)
        payment = SalaryPayment.objects.create(organization=self.organization, employee=self.employee, date=self.day, amount=100)
        preview = self.call(close=True, preview=True)
        self.assertEqual(Decimal(preview["employees"][0]["distributed"]), 20)
        self.assertEqual(Decimal(preview["employees"][0]["accrued"]), 84)
        self.assertEqual(Decimal(preview["employees"][0]["balance"]), -16)
        self.assertFalse(PayrollCalculation.objects.filter(period=self.period).exists())
        key = uuid4()
        self.call(close=True, expected_summary=preview["employees"], operation_key=key)
        self.call(close=True, expected_summary=preview["employees"], operation_key=key)
        self.period.refresh_from_db(); payment.refresh_from_db()
        self.assertEqual(self.period.status, "closed")
        self.assertEqual(self.period.end_date, self.day)
        self.assertEqual(payment.amount, 100)
        self.assertEqual(PayrollCalculation.objects.filter(period=self.period).count(), 1)
        self.assertEqual(PayrollPeriodChange.objects.filter(period=self.period).count(), 1)
        snapshot = PayrollRepairSnapshot.objects.get(calculation__period=self.period)
        self.assertEqual(snapshot.revenue, 200)
        with self.assertRaises(ValidationError): self.call()

    def test_corrections_outside_boundary_cannot_disappear(self):
        correction = IssuedPriceCorrection.objects.create(order=self.order, employee=self.employee, actor=self.owner,
            target_period=self.period, operation_key=uuid4(), old_price=200, new_price=210, salary_delta=7, margin_delta=10, reason="Test")
        self.call(end=str(self.day-timedelta(days=1)))
        self.period.refresh_from_db(); correction.refresh_from_db()
        self.assertIsNone(correction.target_period_id)
        self.assertEqual(payroll_preview(self.period, self.employee)["salary_adjustment"], 0)
        from finance.services import payroll_balance
        self.assertEqual(payroll_balance(self.employee, self.period)["balance"], 7)
        # Legacy conflict is deliberately imported without calling the new create path.
        next_period = PayrollPeriod.objects.bulk_create([PayrollPeriod(organization=self.organization, start_date=self.day,
            end_date=self.day)])[0]
        self.assertEqual(payroll_preview(next_period, self.employee)["salary_adjustment"], 7)
        args = dict(organization=self.organization, user=self.owner, member=self.owner_member, pk=next_period.pk,
            start=str(self.day), end=str(self.day), expected_start=str(self.day), expected_end=str(self.day),
            operation_key=uuid4(), close=True)
        with self.assertRaises(ValidationError):
            change_period(**args, preview=True)
        earlier = self.call(close=True, preview=True, end=str(self.day-timedelta(days=1)))
        self.call(close=True, end=str(self.day-timedelta(days=1)), expected_summary=earlier["employees"])
        preview = change_period(**args, preview=True)
        change_period(**args, expected_summary=preview["employees"])
        correction.refresh_from_db()
        self.assertEqual(correction.target_period_id, next_period.pk)
        self.assertEqual(PayrollCalculation.objects.get(period=next_period, employee=self.employee).salary_amount, 105)
        self.assertEqual(payroll_balance(self.employee)["balance"], 105)

    def test_stale_revision_and_changed_preview_are_rejected(self):
        self.call()
        with self.assertRaises(ValidationError): self.call()
        self.period.refresh_from_db()
        preview = self.call(close=True, preview=True)
        SalaryPayment.objects.create(organization=self.organization, employee=self.employee, date=self.day, amount=1)
        with self.assertRaises(ValidationError): self.call(close=True, expected_summary=preview["employees"])
