import json
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from PIL import Image

from crm.models import CRMBrand, CRMClient, CRMDevice, CRMDocumentSettings, CRMOrder, CRMWarrantyTerm
from finance.models import Employee
from tenancy.models import OrganizationMember, RepairWorkPolicy
from tenancy.onboarding import create_organization_with_owner


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class OriginalReactSettingsTests(TestCase):
    @classmethod
    def account(cls, name, *, confirm=True):
        user = get_user_model().objects.create_user(name, email=f"{name}@example.test")
        user.is_active = confirm
        user.save(update_fields=["is_active"])
        return user

    @classmethod
    def setUpTestData(cls):
        cls.owner = cls.account("react-settings-owner")
        cls.other = cls.account("other-organization-owner")
        cls.worker = cls.account("react-employee")
        cls.unconfirmed = cls.account("unconfirmed-employee", confirm=False)
        cls.org, _ = create_organization_with_owner(slug="react-settings", name="CRM для проверки", owner=cls.owner)
        cls.other_org, _ = create_organization_with_owner(slug="other-settings", name="Другая CRM", owner=cls.other)

    def setUp(self):
        self.client.force_login(self.owner)

    def url(self, name, organization=None, **kwargs):
        return reverse("tenant_crm:" + name, kwargs={"slug": (organization or self.org).slug, **kwargs})

    def test_organization_warnings_documents_and_warranty(self):
        basic = {
            "name": "Проверочная мастерская", "city": "Гомель", "contact_phone": "+375291234567",
            "address": "ул. Проверочная, 10", "time_zone": "Europe/Minsk",
        }
        updated = self.client.post(self.url("repair_react_settings_update_api"), basic)
        self.assertEqual(updated.status_code, 200, updated.content)
        self.assertEqual(updated.json()["settings"]["address"], basic["address"])
        self.assertEqual(self.client.get(self.url("repair_react_settings_api", self.other_org)).status_code, 404)
        warning_url = self.url("repair_react_settings_warnings_api")
        warnings = self.client.get(warning_url).json()["values"]
        warnings["ready_warning_days"] = 14
        self.assertEqual(self.client.post(warning_url, warnings).json()["values"]["ready_warning_days"], 14)

        docs_url = self.url("repair_react_document_settings_api")
        details = self.client.get(docs_url).json()["documents"]
        details.update(workshop_name="Тестовая печать", receipt_terms="Текст для квитанции")
        preview = self.client.post(self.url("repair_react_document_preview_api"), {**details, "document_type": "receipt"})
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertIn("Демонстрационный клиент", preview.json()["html"])
        self.assertIn("Текст для квитанции", preview.json()["html"])
        self.assertEqual(CRMOrder.objects.count(), 0)
        saved = self.client.post(self.url("repair_react_document_settings_update_api"), details)
        self.assertEqual(saved.status_code, 200, saved.content)
        config = CRMDocumentSettings.objects.get(organization=self.org)
        self.assertEqual(config.workshop_name, details["workshop_name"])
        self.assertEqual(config.ready_warning_days, 14)
        term = self.client.post(self.url("repair_react_warranty_term_create_api"), {
            "days": 45, "label": "Сорок пять дней", "is_active": "on", "sort_order": 2,
        })
        self.assertEqual(term.status_code, 200, term.content)
        self.assertTrue(CRMWarrantyTerm.objects.filter(organization=self.org, days=45).exists())

        for organization in (self.org, self.other_org):
            customer = CRMClient.objects.create(organization=organization, name=organization.slug, phone="+375291234567")
            device = CRMDevice.objects.create(client=customer, device_type="Ноутбук")
            CRMOrder.objects.create(organization=organization, client=customer, device=device)
        own = CRMOrder.objects.get(organization=self.org)
        previews = self.client.get(docs_url).json()["preview_orders"]
        self.assertEqual([row["id"] for row in previews], [own.pk])
        self.assertEqual(previews[0]["receipt_url"], self.url("receipt", pk=own.pk))

    def test_logo_is_private_and_removed_through_original_settings(self):
        buffer = BytesIO()
        Image.new("RGB", (24, 24), "navy").save(buffer, format="PNG")
        logo = SimpleUploadedFile("logo.png", buffer.getvalue(), content_type="image/png")
        with TemporaryDirectory() as temp, self.settings(MEDIA_ROOT=temp):
            upload_url = self.url("repair_react_settings_logo_api")
            uploaded = self.client.post(upload_url, {"action": "upload", "logo": logo})
            self.assertEqual(uploaded.status_code, 200, uploaded.content)
            logo_url = uploaded.json()["logo_url"]
            response = self.client.get(logo_url)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertIn("private", response["Cache-Control"])
            self.assertEqual(b"".join(response.streaming_content), buffer.getvalue())
            self.client.force_login(self.other)
            self.assertEqual(self.client.get(logo_url).status_code, 404)
            self.client.force_login(self.owner)
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(upload_url, {"action": "remove"})
            self.assertEqual(response.json(), {"logo_url": None})
            self.assertEqual(self.client.get(logo_url).status_code, 404)

    def test_catalog_and_workflow_use_org_scoped_mutations(self):
        foreign_brand = CRMBrand.objects.create(organization=self.other_org, name="Чужой бренд")
        token_url = self.url("repair_react_device_catalog_token_api", kind="brands")
        data = {"name": "Свой бренд", "sort_order": 0, "is_active": "on", "token": self.client.get(token_url).json()["token"]}
        create_url = self.url("repair_react_device_catalog_create_api", kind="brands")
        saved = self.client.post(create_url, data)
        self.assertEqual(saved.status_code, 201, saved.content)
        self.assertFalse(self.client.post(create_url, data).json()["created"])
        self.assertEqual(self.client.post(
            self.url("repair_react_device_catalog_active_api", kind="brands", item_id=foreign_brand.pk),
            {"is_active": "0"},
        ).status_code, 404)
        catalog = self.client.get(self.url("repair_react_device_catalog_api")).json()
        self.assertEqual([row["name"] for row in catalog["brands"]], ["Свой бренд"])
        issue = self.client.post(self.url("repair_react_settings_issues_api"), {
            "name": "Перезапуск", "text": "Перезапускается во время работы", "sort_order": 0, "is_active": "on",
        })
        self.assertEqual(issue.status_code, 201, issue.content)
        policy = self.client.post(self.url("repair_react_work_policy_api"), {"enabled": "1"})
        self.assertEqual(policy.status_code, 200, policy.content)
        self.assertTrue(RepairWorkPolicy.objects.get(organization=self.org).enabled)

        statuses = self.client.get(self.url("repair_react_statuses_api")).json()
        token = self.client.get(self.url("repair_react_status_create_token_api", kind="status")).json()["token"]
        status_url = self.url("repair_react_status_create_api")
        payload = {
            "name": "Ожидает проверку", "system_state": "diagnostic", "color": "#0044ee",
            "display_order": 900, "token": token, "graph_revision": statuses["graph_revision"],
        }
        status = self.client.post(status_url, payload)
        self.assertEqual(status.status_code, 201, status.content)
        self.assertNotEqual(status.json()["graph_revision"], statuses["graph_revision"])
        self.assertEqual(self.client.post(status_url, payload).status_code, 200)

    def test_scoped_client_transfer_preview_apply_and_xlsx_download(self):
        def upload():
            content = "Имя;Телефон\nИмпортированный клиент;+375290000012\n".encode()
            return SimpleUploadedFile("clients.csv", content, content_type="text/csv")

        CRMClient.objects.create(organization=self.other_org, name="Чужой клиент", phone="+375290000013")
        scan = self.client.post(self.url("repair_client_transfer_scan"), {"file": upload()})
        self.assertEqual(scan.status_code, 200, scan.content)
        mapping = json.dumps(scan.json()["mapping"])
        preview = self.client.post(self.url("repair_client_transfer_preview"), {"file": upload(), "mapping": mapping})
        self.assertEqual(preview.status_code, 200, preview.content)
        for retry in range(2):
            applied = self.client.post(self.url("repair_client_transfer_apply"), {
                "file": upload(), "mapping": mapping, "preview_token": preview.json()["preview_token"], "approvals": "[]",
            })
            self.assertEqual(applied.status_code, 200, (retry, applied.content))
        self.assertEqual(CRMClient.objects.filter(organization=self.org).count(), 1)
        download = self.client.get(self.url("repair_client_transfer_export"))
        self.assertEqual(download.status_code, 200)
        with BytesIO(b"".join(download.streaming_content)) as stream:
            workbook = load_workbook(stream, read_only=True)
            rows = list(workbook.active.values)
            workbook.close()
        self.assertEqual([row[0] for row in rows[1:]], ["Импортированный клиент"])
        history = self.client.get(self.url("repair_client_transfer_history_export"))
        self.assertEqual(history.status_code, 200)
        with BytesIO(b"".join(history.streaming_content)) as stream:
            workbook = load_workbook(stream, read_only=True)
            self.assertEqual(workbook.sheetnames, ["Клиенты", "Устройства", "Ремонты"])
            workbook.close()
        self.assertEqual(self.client.get(self.url("repair_client_transfer_history_export", self.other_org)).status_code, 404)

    def test_employee_invitation_uses_only_confirmed_platform_account(self):
        start_count = get_user_model().objects.count()
        invite = self.url("repair_react_employee_invite")
        options = self.client.get(self.url("repair_react_employee_create_options")).json()
        self.assertTrue(options["can_invite"])
        self.assertFalse(options["can_create"])
        self.assertEqual(self.client.post(self.url("repair_react_employee_create"), {}).status_code, 405)
        unknown = self.client.post(invite, {"email": "nobody@example.test", "role": "master"})
        unconfirmed = self.client.post(invite, {"email": self.unconfirmed.email, "role": "master"})
        confirmed = self.client.post(invite, {"email": self.worker.email, "role": "master"})
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        self.assertEqual(confirmed.json(), unknown.json())
        self.assertEqual(confirmed.json(), unconfirmed.json())
        self.assertEqual(get_user_model().objects.count(), start_count)
        self.assertFalse(OrganizationMember.objects.filter(organization=self.org, user=self.unconfirmed).exists())
        membership = OrganizationMember.objects.get(organization=self.org, user=self.worker)
        self.assertEqual(membership.status, OrganizationMember.Status.INVITED)
        self.assertEqual([m.to for m in mail.outbox], [[self.worker.email]])
        worker = Client()
        worker.force_login(self.worker)
        self.assertEqual(worker.get(self.url("repair_react_settings_api")).status_code, 404)
        accepted = worker.post(reverse("crm_invitations"), {"membership": membership.pk})
        self.assertEqual(accepted.status_code, 302)
        self.assertEqual(worker.get(self.url("repair_react_settings_api")).status_code, 403)
        detail = self.client.get(self.url("repair_react_employee_detail_api", member_id=membership.pk))
        self.assertEqual(detail.json()["employee"]["email"], self.worker.email)
        self.assertNotIn("username", detail.json()["employee"])
        foreign_api = worker.post(self.url("repair_react_employee_percent_api", member_id=membership.pk), {"percent": "50"})
        self.assertEqual(foreign_api.status_code, 403)
        rate = self.client.post(self.url("repair_react_employee_percent_api", member_id=membership.pk), {"percent": "25"})
        self.assertEqual(rate.json()["percent"], "25")

    def test_suspended_membership_can_reactivate_only_after_approval(self):
        suspended_unaccepted = OrganizationMember.objects.create(
            user=self.worker, organization=self.org, role=OrganizationMember.Role.ADMIN,
            status=OrganizationMember.Status.SUSPENDED,
        )
        access = self.url("repair_react_employee_access_api", member_id=suspended_unaccepted.pk)
        self.assertEqual(self.client.post(access, {"active": "1"}).status_code, 403)
        suspended_unaccepted.refresh_from_db()
        self.assertEqual(suspended_unaccepted.status, OrganizationMember.Status.SUSPENDED)

        approved = OrganizationMember.objects.create(
            user=self.other, organization=self.org, role=OrganizationMember.Role.ADMIN,
            status=OrganizationMember.Status.APPROVED,
        )
        access = self.url("repair_react_employee_access_api", member_id=approved.pk)
        self.assertEqual(self.client.post(access, {"active": "0"}).json()["status"], "suspended")
        self.assertTrue(self.client.get(
            self.url("repair_react_employee_detail_api", member_id=approved.pk),
        ).json()["employee"]["can_reactivate"])
        self.assertEqual(self.client.post(access, {"active": "1"}).json()["status"], "approved")

    def test_database_rejects_employee_from_another_organization(self):
        foreign_employee = Employee.objects.create(organization=self.other_org, name="Чужой сотрудник")
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMember.objects.create(
                organization=self.org, user=self.worker, role=OrganizationMember.Role.MASTER,
                employee=foreign_employee,
            )
        member = OrganizationMember.objects.create(
            organization=self.org, user=self.worker, role=OrganizationMember.Role.MASTER,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMember.objects.filter(pk=member.pk).update(employee=foreign_employee)
