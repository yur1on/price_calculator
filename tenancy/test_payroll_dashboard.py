"""Read-only payroll projections must preserve the authoritative money values."""
from decimal import Decimal
from django.test import TestCase
from finance.models import Employee, PayrollPeriod, SalaryPayment, ExpenseCategory, DistributedExpense
from finance.services import payroll_preview
from tenancy.finance_services import payroll_debt, close_tenant_payroll
from tenancy.test_react_operations import RepairOperationsTests


class PayrollDashboardTests(TestCase):
    setUpTestData = classmethod(RepairOperationsTests.setUpTestData.__func__)
    url = RepairOperationsTests.url
    get = RepairOperationsTests.get

    def setUp(self):
        self.client.force_login(self.owner)
        self.period = PayrollPeriod.objects.create(organization=self.org, start_date=self.date, end_date=self.date)
        from finance.models import RepairFinance
        RepairFinance.objects.create(organization=self.org, employee=self.employee, date=self.date,
            description='Dashboard repair', revenue=Decimal('200.01'), part_cost=Decimal('60'), master_percent=50)
        self.advance_employee = Employee.objects.create(organization=self.org, name='Аванс', default_percent=50)
        SalaryPayment.objects.create(organization=self.org, employee=self.advance_employee, date=self.date,
            amount=Decimal('30.01'))
        category = ExpenseCategory.objects.create(organization=self.org, name='Инструменты')
        expense = DistributedExpense.objects.create(organization=self.org, category=category, name='Инструменты',
            total_cost=Decimal('20.02'), periods_count=2, start_date=self.date)
        expense.employees.add(self.employee)

    def detail(self, **kwargs):
        return self.get('repair_react_payroll_period_api', period_pk=self.period.pk, **kwargs)

    def test_summary_separates_period_values_from_all_time_balances(self):
        data = self.detail()
        preview = payroll_preview(self.period, self.employee)
        summary = data['summary']
        self.assertEqual(Decimal(summary['accrued']), preview['salary_amount'])
        self.assertEqual(Decimal(summary['distributed']), preview['distributed_costs'])
        self.assertEqual(Decimal(summary['paid']), Decimal('30.01'))
        self.assertEqual(Decimal(summary['debt']), payroll_debt(self.org, self.employee)[2])
        self.assertEqual(Decimal(summary['advance']), Decimal('30.01'))
        filtered = self.client.get(self.url('repair_react_payroll_period_api', period_pk=self.period.pk), {'q':'Аванс'}).json()
        self.assertEqual(filtered['summary'], summary)
        self.assertEqual(len(filtered['employees']), 1)
        self.assertEqual(len(data['payment_history']['items']), 1)

    def test_employee_detail_retains_existing_formula_and_distribution_parts(self):
        preview = payroll_preview(self.period, self.employee)
        data = self.get('repair_react_payroll_employee_api', period_pk=self.period.pk, employee_pk=self.employee.pk)
        self.assertEqual(Decimal(data['accrued']), preview['salary_amount'])
        breakdown = data['breakdown']
        self.assertEqual(Decimal(breakdown['before_expenses']) - Decimal(breakdown['expense_effect']) + Decimal(breakdown['adjustments']), Decimal(data['accrued']))
        self.assertEqual(Decimal(breakdown['payable']), max(payroll_debt(self.org, self.employee)[2], Decimal('0')))
        self.assertEqual(Decimal(breakdown['expense_effect']), Decimal('5.01'))
        for field in ('revenue', 'parts_cost', 'salary_base', 'percent'):
            self.assertEqual(Decimal(data['repairs']['items'][0][field]), preview['repairs'][0][field])
        self.assertEqual(Decimal(data['repairs']['items'][0]['salary_amount']), preview['salary_amount'])
        self.assertLess(Decimal(data['repairs']['items'][0]['salary_amount']), preview['repairs'][0]['salary_amount'])
        self.assertEqual(data['distributions'][0]['part_number'], 1)
        self.assertEqual(data['distributions'][0]['parts_count'], 2)

    def test_master_open_period_detail_uses_net_repair_salary(self):
        self.client.force_login(self.master)
        data = self.get('repair_react_my_salary_period_api', period_pk=self.period.pk)
        preview = payroll_preview(self.period, self.employee)
        self.assertEqual(Decimal(data['accrued']), preview['salary_amount'])
        self.assertEqual(Decimal(data['repairs']['items'][0]['salary_amount']), preview['salary_amount'])
        self.assertLess(Decimal(data['repairs']['items'][0]['salary_amount']), preview['repairs'][0]['salary_amount'])

    def test_2000_30_35_consistent_across_payroll_payment_and_master_apis(self):
        from uuid import uuid4
        from finance.models import RepairFinance
        from tenancy.finance_services import pay_tenant_salary
        from tenancy.models import OrganizationMember
        repair = RepairFinance.objects.get(organization=self.org, employee=self.employee)
        repair.revenue = Decimal('2000.00')
        repair.part_cost = Decimal('0.00')
        repair.master_percent = Decimal('35.00')
        repair.save()
        self.employee.default_percent = Decimal('35.00')
        self.employee.save(update_fields=['default_percent'])
        expense = DistributedExpense.objects.get(organization=self.org)
        expense.total_cost = Decimal('30.00')
        expense.periods_count = 1
        expense.save()
        preview = payroll_preview(self.period, self.employee)
        self.assertEqual(preview['salary_amount'], Decimal('689.50'))
        listing = self.detail()
        self.assertEqual(Decimal(listing['summary']['accrued']), Decimal('689.50'))
        employee_api = self.get('repair_react_payroll_employee_api', period_pk=self.period.pk, employee_pk=self.employee.pk)
        self.assertEqual(Decimal(employee_api['repairs']['items'][0]['salary_amount']), Decimal('689.50'))
        options = self.get('repair_react_payroll_payment_options_api')
        employee_option = next(row for row in options['employees'] if row['id'] == self.employee.pk)
        self.assertEqual(Decimal(employee_option['debt']), Decimal('689.50'))
        self.client.force_login(self.master)
        personal = self.get('repair_react_my_salary_api')
        self.assertEqual(Decimal(personal['period_accrued']), Decimal('700.00'))
        self.assertEqual(Decimal(personal['current_debt']), Decimal('689.50'))
        personal_period = self.get('repair_react_my_salary_period_api', period_pk=self.period.pk)
        self.assertEqual(Decimal(personal_period['accrued']), Decimal('689.50'))
        self.assertEqual(Decimal(personal_period['repairs']['items'][0]['salary_amount']), Decimal('689.50'))
        self.client.force_login(self.owner)
        member = OrganizationMember.objects.get(organization=self.org, user=self.owner)
        close_tenant_payroll(organization=self.org, user=self.owner, member=member, period_id=self.period.pk)
        closed = self.get('repair_react_payroll_employee_api', period_pk=self.period.pk, employee_pk=self.employee.pk)
        self.assertEqual(Decimal(closed['accrued']), Decimal('689.50'))
        pay_tenant_salary(organization=self.org, user=self.owner, member=member, employee_id=self.employee.pk,
                          amount=Decimal('200.00'), date=self.date, operation_key=uuid4())
        after = self.get('repair_react_payroll_employee_api', period_pk=self.period.pk, employee_pk=self.employee.pk)
        self.assertEqual(Decimal(after['current_debt']), Decimal('489.50'))

    def test_closed_period_uses_immutable_snapshots_and_current_advances(self):
        from tenancy.models import OrganizationMember
        member = OrganizationMember.objects.get(organization=self.org, user=self.owner)
        close_tenant_payroll(organization=self.org, user=self.owner, member=member, period_id=self.period.pk)
        self.period.refresh_from_db()
        from finance.models import PayrollCalculation
        before = list(PayrollCalculation.objects.filter(period=self.period).values())
        data = self.detail()
        self.assertEqual(Decimal(data['summary']['accrued']), sum(row['salary_amount'] for row in before))
        self.get('repair_react_payroll_employee_api', period_pk=self.period.pk, employee_pk=self.employee.pk)
        self.assertEqual(before, list(PayrollCalculation.objects.filter(period=self.period).values()))

    def test_master_and_other_organization_are_denied(self):
        self.client.force_login(self.master)
        self.detail(expected=403)
        self.client.force_login(self.outsider)
        self.detail(expected=404)


from tenancy.test_issued_price import IssuedPriceTests


class PayrollCorrectionProjectionTests(TestCase):
    setUpTestData = classmethod(IssuedPriceTests.setUpTestData.__func__)
    account = staticmethod(IssuedPriceTests.account)
    route = IssuedPriceTests.route
    intake_payload = IssuedPriceTests.intake_payload
    create_order = IssuedPriceTests.create_order
    setUp = IssuedPriceTests.setUp
    change = IssuedPriceTests.change

    def test_closed_period_correction_is_displayed_once_in_new_period(self):
        from django.utils import timezone
        from datetime import timedelta
        from finance.models import IssuedPriceCorrection, PayrollCalculation, PayrollRepairSnapshot
        day = timezone.localdate()
        original = PayrollPeriod.objects.create(organization=self.organization, start_date=day, end_date=day)
        close_tenant_payroll(organization=self.organization, user=self.owner, member=self.owner_member, period_id=original.pk)
        historical = list(PayrollCalculation.objects.filter(period=original).values())
        snapshots = list(PayrollRepairSnapshot.objects.filter(calculation__period=original).values())
        # A new current period; move only the original test period's dates before today.
        PayrollPeriod.objects.filter(pk=original.pk).update(start_date=day-timedelta(days=1), end_date=day-timedelta(days=1))
        current = PayrollPeriod.objects.create(organization=self.organization, start_date=day, end_date=day)
        self.change(250)
        correction = IssuedPriceCorrection.objects.get(order=self.order)
        url = self.route('repair_react_payroll_period_api', period_pk=current.pk)
        payload = self.client.get(url).json()
        self.assertEqual(payload['summary']['adjustments'], str(correction.salary_delta))
        self.assertEqual(len(payload['corrections']), 1)
        expected = payroll_preview(current, self.employee)['salary_amount']
        self.assertEqual(Decimal(payload['summary']['accrued']), expected)
        employee_url = self.route('repair_react_payroll_employee_api', period_pk=current.pk, employee_pk=self.employee.pk)
        self.assertEqual(len(self.client.get(employee_url).json()['corrections']), 1)
        self.assertEqual(historical, list(PayrollCalculation.objects.filter(period=original).values()))
        self.assertEqual(snapshots, list(PayrollRepairSnapshot.objects.filter(calculation__period=original).values()))
