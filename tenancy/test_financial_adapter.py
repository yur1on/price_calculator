from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from finance.models import Employee, PayrollPeriod, SalaryPayment
from finance.services import payroll_balance
from tenancy.finance_services import payroll_debt
from tenancy.models import Organization, OrganizationMember

class FinancialAdapterTests(TestCase):
    def setUp(self):
        self.org, _ = Organization.objects.get_or_create(slug="tehsfera", defaults={"name":"Техсфера"})
        self.owner = get_user_model().objects.create_superuser("migration-owner","owner@example.test","test-password")
        OrganizationMember.objects.create(organization=self.org,user=self.owner,role="owner",status="approved")
        self.employee = Employee.objects.create(organization=self.org,name="Мастер",default_percent=Decimal("37.50"))
        self.period = PayrollPeriod.objects.create(organization=self.org,start_date=date(2026,1,1),end_date=date(2026,1,31))
        SalaryPayment.objects.create(organization=self.org,employee=self.employee,date=date(2026,1,20),amount=Decimal("100.01"))

    def test_adapter_uses_existing_backend_balance(self):
        expected = payroll_balance(self.employee,self.period)
        accrued,paid,debt=payroll_debt(self.org,self.employee)
        self.assertEqual(accrued,expected["closed_accrued"]+expected["preliminary"])
        self.assertEqual(paid,expected["paid"])
        self.assertEqual(debt,expected["balance"])
        self.assertEqual(debt,Decimal("-100.01"))
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.default_percent,Decimal("37.50"))

    def test_original_and_react_orders_share_data(self):
        self.client.force_login(self.owner)
        response=self.client.get(reverse("tenant_crm:repair_react_orders_api",kwargs={"slug":"tehsfera"}))
        self.assertEqual(response.status_code,200)

    def test_client_cannot_access_internal_api(self):
        user=get_user_model().objects.create_user("ordinary-client",password="test-password")
        self.client.force_login(user)
        response=self.client.get(reverse("tenant_crm:repair_react_orders_api",kwargs={"slug":"tehsfera"}))
        self.assertEqual(response.status_code,404)

    def test_unknown_organization_is_inaccessible(self):
        self.client.force_login(self.owner)
        response=self.client.get(reverse("tenant_crm:repair_react_orders_api",kwargs={"slug":"other"}))
        self.assertEqual(response.status_code,404)


class ExistingWorkflowMigrationTests(TestCase):
    def test_existing_orders_keep_state_and_gain_usable_transitions(self):
        import importlib
        from django.apps import apps
        from django.db import connection
        from crm.models import CRMClient, CRMDevice, CRMOrder, CRMEvent
        from tenancy.models import OrganizationRepairStatus, OrganizationRepairTransition
        org, _ = Organization.objects.get_or_create(slug="tehsfera", defaults={"name": "Техсфера"})
        OrganizationRepairTransition.objects.filter(organization=org).delete()
        OrganizationRepairStatus.objects.filter(organization=org).delete()
        owner = get_user_model().objects.create_superuser("legacy-workflow-owner", "owner@example.test", "test")
        OrganizationMember.objects.create(organization=org,user=owner,role="owner",status="approved")
        client = CRMClient.objects.create(organization=org,name="Тест",phone="+375290000001")
        device = CRMDevice.objects.create(client=client,device_type="Телефон")
        order = CRMOrder.objects.create(organization=org,client=client,device=device,issue_description="Тест")
        before = (order.status,order.updated_at,order.number)
        migration = importlib.import_module("tenancy.migrations.0007_existing_repair_workflow")
        with connection.schema_editor() as editor:
            migration.provision(apps,editor)
            migration.provision(apps,editor)
        order.refresh_from_db()
        self.assertEqual((order.status,order.updated_at,order.number),before)
        self.assertEqual(OrganizationRepairStatus.objects.filter(organization=org).count(),8)
        self.client.force_login(owner)
        url=reverse("tenant_crm:repair_react_order_status_api",kwargs={"slug":"tehsfera","pk":order.pk})
        response=self.client.post(url,{"status":"diagnostic","workflow_revision":"0"})
        self.assertEqual(response.status_code,200,response.content)
        order.refresh_from_db()
        self.assertEqual(order.status,"diagnostic")
        self.assertTrue(CRMEvent.objects.filter(order=order,event_type="status").exists())
