from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.core.exceptions import ValidationError
from decimal import Decimal
from finance.models import Employee, RepairFinance
from crm.models import CRMEvent, CRMOrder
from tenancy.staff_services import assign_master

from tenancy.test_react_orders import ReactRepairOrderTests
from tenancy.document_services import require_document_owner, require_document_printer
from tenancy.order_services import order_writable_by_member


class MasterOperationalPermissionsTests(ReactRepairOrderTests):
    def test_master_print_permission_does_not_grant_template_settings(self):
        require_document_printer(organization=self.organization, user=self.master, member=self.master_member)
        with self.assertRaises(PermissionDenied):
            require_document_owner(organization=self.organization, user=self.master, member=self.master_member)

    def test_master_can_write_workshop_order_assigned_to_another_performer(self):
        self.client.force_login(self.owner)
        order = self.create_order()
        order_writable_by_member(self.organization, self.master, self.master_member, order.pk)


class AssignmentRegressionTests(ReactRepairOrderTests):
    def test_unassigned_order_accepts_employee_without_login_in_card(self):
        self.client.force_login(self.owner)
        order = self.create_order()
        worker = Employee.objects.create(organization=self.organization, name="Мастер без входа", user=None, default_percent=Decimal("35"))
        detail = self.client.get(self.route("repair_react_order_detail_api", pk=order.pk))
        self.assertEqual(detail.status_code, 200, detail.content)
        assignment = detail.json()["actions"]["assignment"]
        self.assertIn(worker.pk, [row["employee_id"] for row in assignment["options"]])
        result = self.client.post(assignment["url"], {"employee_id": worker.pk})
        self.assertEqual(result.status_code, 200, result.content)
        order.refresh_from_db()
        self.assertEqual(order.employee_id, worker.pk)
        self.assertTrue(CRMEvent.objects.filter(order=order, event_type=CRMEvent.Type.EMPLOYEE).exists())

    def test_change_assignee_after_finance_repair_exists(self):
        self.client.force_login(self.owner)
        order = self.create_order()
        first = Employee.objects.create(organization=self.organization, name="Первый", user=None, default_percent=Decimal("35"))
        second = Employee.objects.create(organization=self.organization, name="Второй", user=None, default_percent=Decimal("40"))
        assign_master(organization=self.organization, actor=self.owner, order_id=order.pk, employee_id=first.pk)
        repair = RepairFinance.objects.create(organization=self.organization, date=order.created_at.date(), description="Проверка", revenue=Decimal("2000"), employee=first, master_percent=Decimal("35"))
        CRMOrder.objects.filter(pk=order.pk).update(finance_repair=repair)
        self.client.force_login(self.master)
        result = self.client.post(self.route("repair_react_order_assign_api", pk=order.pk), {"employee_id": second.pk})
        self.assertEqual(result.status_code, 200, result.content)
        order.refresh_from_db(); repair.refresh_from_db()
        self.assertEqual((order.employee_id, repair.employee_id, repair.master_percent), (second.pk, second.pk, Decimal("40")))
        self.assertEqual(list(order.events.filter(event_type=CRMEvent.Type.EMPLOYEE).order_by("pk").values_list("new_value", flat=True)), ["Первый", "Второй"])

    def test_foreign_employee_rejected(self):
        self.client.force_login(self.owner)
        order = self.create_order()
        foreign = Employee.objects.create(organization=self.other, name="Чужой", user=None)
        with self.assertRaises(ValidationError):
            assign_master(organization=self.organization, actor=self.owner, order_id=order.pk, employee_id=foreign.pk)
