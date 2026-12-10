from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from finance.models import Employee, PartItem, RepairFinance, SalaryPayment, StockReceipt, Supplier, SupplierReturn
from tenancy.models import OrganizationMember
from tenancy.onboarding import create_organization_with_owner


class RepairOperationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user(username="repair-operations-owner")
        cls.outsider = users.create_user(username="repair-operations-outsider")
        cls.manager = users.create_user(username="repair-operations-manager")
        cls.master = users.create_user(username="repair-operations-master")
        for user in (cls.owner, cls.outsider, cls.manager, cls.master):
            user.email = f"{user.username}@example.test"
            user.save(update_fields=["email"])
        cls.org, _ = create_organization_with_owner(slug="operation-own", name="Своя мастерская", owner=cls.owner)
        cls.other, _ = create_organization_with_owner(slug="operation-other", name="Чужая мастерская", owner=cls.outsider)
        cls.employee = Employee.objects.create(name="Мастер операций", organization=cls.org, default_percent=Decimal("50.00"))
        OrganizationMember.objects.create(
            user=cls.master, employee=cls.employee, organization=cls.org,
            role=OrganizationMember.Role.MASTER, status=OrganizationMember.Status.APPROVED,
        )
        OrganizationMember.objects.create(
            user=cls.manager, organization=cls.org, role=OrganizationMember.Role.ADMIN,
            status=OrganizationMember.Status.APPROVED,
        )
        cls.supplier = Supplier.objects.create(name="Поставщик своей мастерской", organization=cls.org)
        cls.other_supplier = Supplier.objects.create(name="Поставщик чужой мастерской", organization=cls.other)
        cls.date = timezone.localdate()

    def setUp(self):
        self.client.force_login(self.owner)

    def url(self, name, *, organization=None, **kwargs):
        return reverse(f"tenant_crm:{name}", kwargs={"slug": (organization or self.org).slug, **kwargs})

    def get(self, name, *, expected=200, **kwargs):
        response = self.client.get(self.url(name, **kwargs))
        self.assertEqual(response.status_code, expected, response.content[:1000])
        return response.json()

    def post(self, name, data, *, expected=201, **kwargs):
        response = self.client.post(self.url(name, **kwargs), data)
        self.assertEqual(response.status_code, expected, response.content[:1000])
        return response.json()

    def receipt_fields(self):
        return {
            "supplier": self.supplier.pk, "part_name": "Модуль экрана", "date": self.date.isoformat(),
            "quantity": 2, "unit_cost": "10.00", "order_number": "Приход-1", "warranty_days": 30, "comment": "",
        }

    def create_receipt(self):
        token = self.get("repair_react_stock_receipt_options")["token"]
        payload = {"token": token, **self.receipt_fields()}
        first = self.post("repair_react_stock_receipt_create", payload)
        retry = self.post("repair_react_stock_receipt_create", payload, expected=200)
        self.assertEqual(first["receipt"]["id"], retry["receipt"]["id"])
        self.assertFalse(retry["created"])
        return StockReceipt.objects.get(pk=first["receipt"]["id"])

    def test_stock_supplier_ledger_and_return_keep_original_contracts(self):
        receipt = self.create_receipt()
        stock = self.get("repair_react_stock_api")
        self.assertEqual(stock["counts"], {"available": 2, "unavailable": 0})
        self.assertTrue(stock["can_return_to_supplier"])
        detail = self.get("repair_react_supplier_detail_api", supplier_pk=self.supplier.pk)
        self.assertEqual(detail["summary"]["received"], "20.00")
        self.get("repair_react_supplier_detail_api", supplier_pk=self.other_supplier.pk, expected=404)
        self.get("repair_react_stock_api", organization=self.other, expected=404)

        item = receipt.items.order_by("pk").first()
        route = "repair_supplier_physical_return"
        options = self.get(route, item_pk=item.pk)
        payload = {
            "token": options["token"], "date": options["date"], "supplier_id": self.supplier.pk,
            "reason": "Комплектация поставщика",
        }
        self.assertTrue(self.post(route, payload, item_pk=item.pk)["created"])
        self.assertFalse(self.post(route, payload, item_pk=item.pk, expected=200)["created"])
        self.assertEqual(SupplierReturn.objects.filter(organization=self.org).count(), 1)
        self.assertEqual(self.get("repair_react_stock_api")["counts"]["available"], 1)

    def test_receipt_correction_freezes_original_purchase(self):
        original = self.create_receipt()
        metadata = self.get("repair_react_stock_receipt_metadata", pk=original.pk)
        self.assertTrue(metadata["correction"]["allowed"])
        payload = {
            **self.receipt_fields(), "quantity": 3, "token": metadata["correction"]["token"],
            "revision": metadata["receipt"]["revision"],
        }
        corrected = self.post("repair_react_stock_receipt_correct", payload, pk=original.pk)
        replacement = StockReceipt.objects.get(pk=corrected["receipt"]["id"])
        self.assertEqual(replacement.items.count(), 3)
        self.assertEqual(original.items.filter(status=PartItem.Status.WRITTEN_OFF).count(), 2)
        self.assertFalse(self.post("repair_react_stock_receipt_correct", payload, pk=original.pk, expected=200)["created"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            StockReceipt.objects.filter(pk=original.pk).update(comment="Изменение архивной записи")
        with self.assertRaises(IntegrityError), transaction.atomic():
            original.items.update(status=PartItem.Status.IN_STOCK)

    def test_finance_analytics_and_excel_use_the_same_tenant(self):
        finance_options = self.get("repair_react_finance_entry_options", kind="income")
        self.post("repair_react_finance_entry_create", {
            "token": finance_options["token"], "date": self.date.isoformat(),
            "description": "Поступление за доставку", "amount": "32.00", "comment": "",
        }, kind="income")
        self.assertEqual(self.get("repair_react_finance_api")["summary"]["other_income"], "32.00")
        analytics = self.get("repair_react_analytics_api")
        self.assertEqual(analytics["finance"]["other_income"], "32.00")
        report = self.client.get(analytics["report_url"])
        self.assertEqual(report.status_code, 302)
        self.assertEqual(report.url.split("?", 1)[0], self.url("repair_react_analytics"))

        for route, kwargs in (
            ("analytics_export", {}), ("finance_cash_export", {}), ("stock_history_export", {}),
            ("supplier_reconciliation_export", {"pk": self.supplier.pk}),
        ):
            with self.subTest(route=route):
                response = self.client.get(self.url(route, **kwargs))
                self.assertEqual(response.status_code, 200)
                workbook = load_workbook(BytesIO(response.content), read_only=True)
                self.assertTrue(workbook.sheetnames)
                workbook.close()

        self.client.force_login(self.manager)
        self.get("repair_react_finance_api", expected=403)
        self.get("repair_react_analytics_api", expected=403)
        self.assertEqual(self.client.get(self.url("finance_cash_export")).status_code, 403)

    def test_payroll_closes_native_snapshot_and_master_reads_own_payout(self):
        RepairFinance.objects.create(
            organization=self.org, employee=self.employee, date=self.date, description="Учтённый ремонт",
            revenue=Decimal("100.00"), part_cost=Decimal("20.00"), master_percent=Decimal("50.00"),
        )
        token = self.get("repair_react_payroll_period_options_api")["token"]
        payload = {"token": token, "start_date": self.date.isoformat(), "end_date": self.date.isoformat()}
        period = self.post("repair_react_payroll_period_create_api", payload)["period"]
        closed = self.post("repair_react_payroll_period_close_api", {}, period_pk=period["id"], expected=200)
        self.assertEqual(closed["period"]["status"], "closed")

        token = self.get("repair_react_payroll_payment_options_api")["token"]
        payload = {"token": token, "employee": self.employee.pk, "date": self.date.isoformat(), "amount": "12.00"}
        self.post("repair_react_payroll_payment_create_api", payload, expected=200)
        self.post("repair_react_payroll_payment_create_api", payload, expected=200)
        self.assertEqual(SalaryPayment.objects.filter(organization=self.org).count(), 1)

        self.client.force_login(self.master)
        salary = self.get("repair_react_my_salary_api")
        self.assertEqual(salary["employee_name"], self.employee.name)
        self.assertEqual(salary["current_debt"], "28.00")
        self.assertEqual(salary["closed_calculations"][0]["salary_amount"], "40.00")
        self.get("repair_react_payroll_periods_api", expected=403)
