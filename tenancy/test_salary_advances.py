from datetime import date
from decimal import Decimal
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from finance.models import Employee, PayrollPeriod, PayrollCalculation, RepairFinance, SalaryPayment
from finance.services import close_payroll_period
from tenancy.finance_services import pay_tenant_salary, payroll_debt, salary_position
from tenancy.models import Organization, OrganizationMember


class SalaryAdvanceTests(TestCase):
    def setUp(self):
        self.org, _ = Organization.objects.get_or_create(slug="tehsfera", defaults={"name": "Техсфера"})
        self.owner = get_user_model().objects.create_user("advance-owner")
        self.member = OrganizationMember.objects.create(organization=self.org,user=self.owner,role="owner",status="approved")
        master = get_user_model().objects.create_user("advance-master")
        self.employee = Employee.objects.create(organization=self.org,user=master,name="Мастер",default_percent=50)
        OrganizationMember.objects.create(organization=self.org,user=master,employee=self.employee,role="master",status="approved")
        self.period = PayrollPeriod.objects.create(organization=self.org,start_date=date(2026,1,1),end_date=date(2026,1,31))

    def pay(self, amount, key=None, **changes):
        values = dict(organization=self.org,user=self.owner,member=self.member,
                      employee_id=self.employee.pk,amount=Decimal(amount),date=date(2026,1,10),
                      operation_key=key or uuid4())
        values.update(changes)
        return pay_tenant_salary(**values)

    def accrue(self, revenue):
        return RepairFinance.objects.create(organization=self.org,date=date(2026,1,12),description="Ремонт",
                    revenue=Decimal(revenue),part_cost=0,employee=self.employee,master_percent=50)

    def test_normal_payment(self):
        self.accrue("200")
        self.pay("60")
        self.assertEqual(payroll_debt(self.org,self.employee)[2],Decimal("40.00"))

    def test_advance_without_accrual(self):
        self.pay("80")
        self.assertEqual(salary_position(payroll_debt(self.org,self.employee)[2]),
                         {"kind":"advance","label":"Аванс","amount":"80.00"})

    def test_overpayment_and_later_accrual(self):
        self.accrue("100")
        self.pay("80")
        self.assertEqual(payroll_debt(self.org,self.employee)[2],Decimal("-30.00"))
        self.accrue("60")
        self.assertEqual(payroll_debt(self.org,self.employee)[2],Decimal("0.00"))
        self.accrue("20")
        self.assertEqual(payroll_debt(self.org,self.employee)[2],Decimal("10.00"))

    def test_retry_does_not_duplicate_payment(self):
        key=uuid4()
        first=self.pay("80",key)
        second=self.pay("80",key)
        self.assertEqual(first.pk,second.pk)
        self.assertEqual(SalaryPayment.objects.count(),1)
        with self.assertRaises(ValidationError):
            self.pay("81",key)
        self.assertEqual(SalaryPayment.objects.count(),1)

    def test_nonpositive_amount_rejected(self):
        for amount in ["0","-1"]:
            with self.assertRaises(ValidationError):
                self.pay(amount)
        self.assertFalse(SalaryPayment.objects.exists())

    def test_master_cannot_pay_self(self):
        member=OrganizationMember.objects.get(employee=self.employee)
        with self.assertRaises(PermissionDenied):
            self.pay("80",user=member.user,member=member)
        self.assertFalse(SalaryPayment.objects.exists())

    def test_closed_calculation_is_unchanged(self):
        self.accrue("200")
        close_payroll_period(self.period)
        before=list(PayrollCalculation.objects.filter(period=self.period).values())
        self.pay("150")
        self.assertEqual(list(PayrollCalculation.objects.filter(period=self.period).values()),before)
        self.assertEqual(payroll_debt(self.org,self.employee)[2],Decimal("-50.00"))

    def test_existing_employee_without_login_can_receive_advance(self):
        employee=Employee.objects.create(organization=self.org,name="Сотрудник без аккаунта",default_percent=50)
        payment=self.pay("25",employee_id=employee.pk)
        self.assertEqual(payment.employee_id,employee.pk)
        self.assertEqual(payroll_debt(self.org,employee)[2],Decimal("-25.00"))
