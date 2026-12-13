from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from crm.models import CRMClient, CRMDevice, CRMDocumentSettings, CRMEvent, CRMOrder, CRMWorkItem
from finance.models import PartCatalog, PartItem, StockReceipt, Supplier
from tenancy.models import (
    OrganizationMember, RepairServiceCreationOperation, RepairSystemPolicy, RepairTask, RepairWork, RepairWorkLog,
    RepairWorkPolicy,
)
from tenancy.onboarding import create_organization_with_owner
from tenancy.staff_services import accept_invitation, invite_existing_user


class ReactRepairOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = cls.account("owner-react")
        cls.master = cls.account("master-react")
        other_user = cls.account("other-react")
        cls.organization, cls.owner_member = create_organization_with_owner(
            slug="react-repair", name="Мастерская проверки", owner=cls.owner,
        )
        cls.other, _ = create_organization_with_owner(slug="other-repair", name="Чужая мастерская", owner=other_user)
        invitation = invite_existing_user(
            organization=cls.organization, actor=cls.owner, username=cls.master.get_username(),
            role=OrganizationMember.Role.MASTER,
        )
        cls.master_member = accept_invitation(user=cls.master, member_id=invitation.pk)

    @staticmethod
    def account(username, *, verified=True):
        email = f"{username}@workshops.example"
        user = get_user_model().objects.create_user(username, email=email)
        return user

    def route(self, name, *, organization=None, **kwargs):
        return reverse(f"tenant_crm:{name}", kwargs={"slug": (organization or self.organization).slug, **kwargs})

    def intake_payload(self, **kwargs):
        options = self.client.get(self.route("repair_intake_options"))
        self.assertEqual(options.status_code, 200, options.content)
        return {
            "token": options.json()["token"], "client_name": "Клиент React", "phone": "+375290000026",
            "device_type": "Ноутбук", "issue_description": "Проверить зарядку", **kwargs,
        }

    def create_order(self, **kwargs):
        response = self.client.post(self.route("repair_intake_create"), self.intake_payload(**kwargs))
        self.assertEqual(response.status_code, 201, response.content)
        return CRMOrder.objects.get(organization=self.organization, pk=response.json()["id"])

    def stock(self, organization, part_name):
        supplier = Supplier.objects.create(organization=organization, name="Поставщик заказанной детали")
        part = PartCatalog.objects.create(organization=organization, name=part_name)
        return StockReceipt.objects.create(
            organization=organization, supplier=supplier, part=part, quantity=2,
            unit_cost=Decimal("42.50"), date=timezone.localdate(),
        )

    def test_original_intake_replays_and_preserves_existing_customer_device(self):
        browser = Client(enforce_csrf_checks=True)
        self.assertEqual(browser.get(self.route("repair_intake_options")).status_code, 401)
        unverified = self.account("unverified-react", verified=False)
        browser.force_login(unverified)
        self.assertEqual(browser.get(self.route("repair_intake_options")).status_code, 404)
        browser.force_login(self.owner)
        self.client.force_login(self.owner)
        customer = CRMClient.objects.create(organization=self.organization, name="Клиент с историей", phone="12345")
        device = CRMDevice.objects.create(client=customer, device_type="Ноутбук", model="Тестовая модель")
        foreign = CRMClient.objects.create(organization=self.other, name="Чужой клиент", phone="12345")
        search = self.client.get(self.route("repair_intake_clients"), {"q": "12345"}).json()
        self.assertEqual([item["id"] for item in search["clients"]], [customer.pk])
        self.assertEqual(self.client.get(self.route("repair_intake_client_devices", client_id=foreign.pk)).status_code, 404)
        data = self.intake_payload(existing_client=customer.pk, existing_device=device.pk, agreed_price="120.00")
        self.assertEqual(browser.post(self.route("repair_intake_create"), data).status_code, 403)
        first = self.client.post(self.route("repair_intake_create"), data)
        repeated = self.client.post(self.route("repair_intake_create"), data)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(repeated.status_code, 200, repeated.content)
        payload = first.json()
        self.assertEqual(payload["id"], repeated.json()["id"])
        order = CRMOrder.objects.get(organization=self.organization)
        self.assertEqual((order.client, order.device, order.initial_price), (customer, device, Decimal("120.00")))
        self.assertEqual(order.events.filter(event_type=CRMEvent.Type.CREATED).count(), 1)
        self.assertEqual(self.client.get(payload["receipt_print_url"]).status_code, 409)
        CRMDocumentSettings.objects.create(
            organization=self.organization, workshop_name=self.organization.name, address="Минск", phone="+375290000026",
        )
        receipt = self.client.get(payload["receipt_print_url"])
        self.assertContains(receipt, 'class="receipt-copy"', count=2)
        self.assertContains(receipt, "data-auto-print")
        self.assertContains(receipt, payload["react_url"])
        self.assertContains(self.client.get(self.route("act", pk=order.pk)), "Акт выполненных работ")

    def test_original_edit_form_records_change_and_enforces_the_order_scope(self):
        self.client.force_login(self.owner)
        order = self.create_order(assignee=self.master_member.pk)
        target = self.route("order_edit", pk=order.pk)
        self.assertContains(self.client.get(target), "Редактировать ремонт")
        self.assertEqual(self.client.get(self.route("order_edit", organization=self.other, pk=order.pk)).status_code, 404)
        self.client.force_login(self.master)
        result = self.client.post(target, {
            "issue_description": "Проверить плату питания", "diagnostic_result": "Повреждён разъём",
            "internal_note": "", "warranty_days": "30", "estimated_work_minutes_snapshot": "90",
        })
        self.assertRedirects(result, self.route("repair_react_order_detail", pk=order.pk), fetch_redirect_response=False)
        order.refresh_from_db()
        self.assertEqual(order.diagnostic_result, "Повреждён разъём")
        self.assertTrue(order.events.filter(event_type=CRMEvent.Type.WARRANTY, new_value="30").exists())
        # Printing is operational; missing workshop document settings still block it.
        self.assertEqual(self.client.get(self.route("receipt", pk=order.pk)).status_code, 409)

    def test_catalog_and_custom_status_preserve_validation_and_retries(self):
        self.client.force_login(self.owner)
        token = self.client.get(self.route("repair_react_service_create_token")).json()["token"]
        catalog_url = self.route("repair_react_services_api")
        service_data = {"token": token, "name": "Замена разъёма", "default_price": "31.00", "sort_order": "0"}
        response = self.client.post(catalog_url, service_data)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.client.post(catalog_url, service_data).status_code, 200)
        self.assertEqual(self.client.post(catalog_url, {**service_data, "default_price": "32.00"}).status_code, 409)
        self.assertEqual(RepairServiceCreationOperation.objects.filter(organization=self.organization).count(), 1)

        status_listing = self.client.get(self.route("repair_react_statuses_api")).json()
        key = self.client.get(self.route("repair_react_status_create_token_api", kind="status")).json()["token"]
        status_data = {
            "token": key, "graph_revision": status_listing["graph_revision"], "name": "Проверяем устройство",
            "system_state": "diagnostic", "color": "#123ABC", "display_order": "5",
        }
        endpoint = self.route("repair_react_status_create_api")
        created = self.client.post(endpoint, status_data)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(self.client.post(endpoint, status_data).status_code, 200)
        self.assertEqual(self.client.post(endpoint, {**status_data, "name": "Другой статус"}).status_code, 409)
        self.client.force_login(self.master)
        self.assertEqual(self.client.post(endpoint, status_data).status_code, 403)

    def test_parts_keep_purchase_data_private_and_retry_safely(self):
        self.client.force_login(self.owner)
        order = self.create_order(assignee=self.master_member.pk)
        part = self.stock(self.organization, "Разъём USB").items.first()
        foreign = self.stock(self.other, "Чужая деталь").items.first()
        self.client.force_login(self.master)
        result = self.client.get(self.route("repair_react_order_parts_available_api", pk=order.pk))
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual({item["name"] for item in result.json()["items"]}, {"Разъём USB"})
        self.assertNotContains(result, "42.50")
        install = self.route("repair_react_order_parts_install_api", pk=order.pk)
        self.assertEqual(self.client.post(install, {"item_id": foreign.pk}).status_code, 404)
        installed = self.client.post(install, {"item_id": part.pk})
        self.assertEqual(installed.status_code, 201, installed.content)
        repeated = self.client.post(install, {"item_id": part.pk})
        self.assertEqual(repeated.json(), {"id": installed.json()["id"], "changed": False})
        self.assertEqual(order.part_usages.count(), 1)
        return_url = self.route("repair_react_order_parts_return_api", pk=order.pk, usage_pk=installed.json()["id"])
        self.assertEqual(self.client.post(return_url).status_code, 200)
        self.assertEqual(self.client.post(return_url).status_code, 409)
        part.refresh_from_db()
        self.assertEqual(part.status, PartItem.Status.IN_STOCK)

    def test_task_and_result_keep_the_source_policy_and_audit_trail(self):
        RepairWorkPolicy.objects.create(organization=self.organization, enabled=True)
        self.client.force_login(self.owner)
        order = self.create_order(assignee=self.master_member.pk)
        self.assertEqual(order.work_policy_version, 2)
        endpoint = self.route("repair_react_tasks_api", pk=order.pk)
        submitted = {"title": "Проверить разъём", "operation_key": uuid4(), "executor_id": self.master_member.employee_id}
        response = self.client.post(endpoint, submitted)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.client.post(endpoint, submitted).status_code, 200)
        task_id = response.json()["item"]["id"]
        task = self.client.get(endpoint).json()["items"][0]
        for operation, extra in (("start", {}), ("result", {"description": "Разъём исправен"}), ("complete", {})):
            response = self.client.post(self.route("repair_react_task_action_api", pk=order.pk, task_pk=task_id), {
                "action": operation, "expected_revision": task["revision"], "operation_key": uuid4(), **extra,
            })
            self.assertEqual(response.status_code, 200, response.content)
            task = response.json()["item"]
        self.assertEqual(task["state"], RepairTask.State.DONE)
        self.assertEqual(self.client.get(endpoint).json()["items"][0]["results"][0]["description"], "Разъём исправен")
        work_log = RepairWorkLog.objects.get(task_id=task_id)
        self.assertEqual(work_log.description, "Разъём исправен")
        with self.assertRaises(IntegrityError), transaction.atomic():
            RepairWorkLog.objects.filter(pk=work_log.pk).update(description="Изменение исходной записи")
        with self.assertRaises(IntegrityError), transaction.atomic():
            RepairTask.objects.filter(pk=task_id).update(title="Изменение завершённой задачи")

    def test_postgresql_new_repair_uses_the_source_priced_projection(self):
        if connection.vendor != "postgresql":
            self.skipTest("Исходный режим финансовой проекции требует PostgreSQL.")
        RepairSystemPolicy.objects.create(organization=self.organization, enabled=True)
        self.client.force_login(self.owner)
        order = self.create_order(assignee=self.master_member.pk)
        endpoint = self.route("experimental_repair_works", pk=order.pk)
        data = {"operation_key": uuid4(), "name": "Замена разъёма", "quantity": "1.00", "unit_price": "45.50"}
        created = self.client.post(endpoint, data)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(self.client.post(endpoint, data).status_code, 200)
        work = RepairWork.objects.get(organization=self.organization, pk=created.json()["item"]["id"])
        self.assertEqual(work.projection.order, order)
        self.assertEqual(work.projection.total, Decimal("45.50"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            CRMWorkItem.objects.filter(pk=work.projection_id).update(unit_price=Decimal("1.00"))
