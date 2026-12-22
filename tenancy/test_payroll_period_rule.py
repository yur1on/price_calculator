from datetime import date
from django.core.exceptions import ValidationError
from django.test import TestCase, TransactionTestCase
from finance.models import PayrollPeriod
from tenancy.test_react_orders import ReactRepairOrderTests


class PayrollPeriodRuleTests(ReactRepairOrderTests):
    def test_one_open_per_organization_and_other_organization_isolated(self):
        first = PayrollPeriod.objects.create(organization=self.organization, start_date=date(2026, 1, 1), end_date=date(2026, 1, 14))
        with self.assertRaises(ValidationError):
            PayrollPeriod.objects.create(organization=self.organization, start_date=date(2026, 1, 15), end_date=date(2026, 1, 28))
        foreign = PayrollPeriod.objects.create(organization=self.other, start_date=date(2026, 1, 1), end_date=date(2026, 1, 14))
        self.assertEqual(foreign.status, PayrollPeriod.Status.OPEN)
        first.status = PayrollPeriod.Status.CLOSED
        first.save(update_fields=["status"])
        next_period = PayrollPeriod.objects.create(organization=self.organization, start_date=date(2026, 1, 15), end_date=date(2026, 1, 28))
        self.assertEqual(next_period.status, PayrollPeriod.Status.OPEN)
        with self.assertRaises(ValidationError):
            PayrollPeriod.objects.create(organization=self.organization, start_date=date(2026, 1, 10), end_date=date(2026, 1, 20), status=PayrollPeriod.Status.CLOSED)

    def test_legacy_multiple_open_periods_block_debt_and_payment_without_changing_rows(self):
        from tenancy.finance_services import payroll_debt, pay_tenant_salary, open_payroll_period_conflict
        from finance.models import Employee, SalaryPayment
        from uuid import uuid4
        from django.urls import reverse
        rows = PayrollPeriod.objects.bulk_create([
            PayrollPeriod(organization=self.organization, start_date=date(2026, 1, 1), end_date=date(2026, 1, 14)),
            PayrollPeriod(organization=self.organization, start_date=date(2026, 1, 15), end_date=date(2026, 1, 28)),
        ])
        self.assertEqual(len(open_payroll_period_conflict(self.organization)), 2)
        worker = Employee.objects.create(organization=self.organization, name="Мастер проверки", user=None)
        with self.assertRaises(ValidationError):
            payroll_debt(self.organization, worker)
        with self.assertRaises(ValidationError):
            pay_tenant_salary(organization=self.organization, user=self.owner, member=self.owner_member,
                              employee_id=worker.pk, amount=10, date=date(2026, 1, 20), operation_key=uuid4())
        with self.assertRaises(ValidationError):
            SalaryPayment.objects.create(organization=self.organization, employee=worker, date=date(2026, 1, 20), amount=10)
        self.client.force_login(self.owner)
        listing = self.client.get(self.route("repair_react_payroll_periods_api"))
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertFalse(listing.json()["can_pay"])
        self.assertEqual(len(listing.json()["conflicting_open_periods"]), 2)
        self.assertEqual(listing.json()["confirmed_accrued"], "0.00")
        self.assertEqual(listing.json()["actual_paid"], "0.00")
        response = self.client.get(self.route("repair_react_payroll_payment_options_api"))
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn("01.01.2026", response.json()["error"])
        self.assertEqual(PayrollPeriod.objects.filter(pk__in=[row.pk for row in rows], status="open").count(), 2)

    def test_open_period_end_can_change_without_overlap(self):
        period = PayrollPeriod.objects.create(organization=self.organization, start_date=date(2026, 2, 1), end_date=date(2026, 2, 14))
        period.end_date = date(2026, 2, 20)
        period.save(update_fields=["end_date"])
        period.refresh_from_db()
        self.assertEqual(period.end_date, date(2026, 2, 20))


class PayrollPeriodConcurrencyTests(TransactionTestCase):
    def test_simultaneous_creations_cannot_leave_two_open_periods(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from tenancy.models import Organization
        organization = Organization.objects.create(slug="concurrent-payroll", name="Параллельный расчёт")
        barrier = Barrier(2)

        def create(start):
            from django.db import connections
            barrier.wait()
            try:
                PayrollPeriod.objects.create(organization=organization, start_date=start,
                    end_date=date(2026, 3, 31) if start.day > 14 else date(2026, 3, 14))
                return "created"
            except ValidationError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(create, [date(2026, 3, 1), date(2026, 3, 15)]))
        self.assertCountEqual(outcomes, ["created", "rejected"])
        self.assertEqual(PayrollPeriod.objects.filter(organization=organization, status="open").count(), 1)
