from uuid import uuid4
from django.test import TestCase, Client
from tenancy.test_issued_price import IssuedPriceTests


class OrderModalApiTests(TestCase):
    setUpTestData = classmethod(IssuedPriceTests.setUpTestData.__func__)
    account = staticmethod(IssuedPriceTests.account)
    route = IssuedPriceTests.route
    intake_payload = IssuedPriceTests.intake_payload
    create_order = IssuedPriceTests.create_order
    setUp = IssuedPriceTests.setUp

    def test_owner_metadata_hides_technical_fields_and_master_has_no_price(self):
        url = self.route("order_edit", pk=self.order.pk)
        response = self.client.get(url, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 200)
        fields = {f["name"]: f for f in response.json()["fields"]}
        self.assertTrue(fields["expected_price"]["hidden"])
        self.assertTrue(fields["operation_key"]["hidden"])
        self.assertIn("correction_price", fields)
        self.client.force_login(self.master)
        fields = self.client.get(url, HTTP_ACCEPT="application/json").json()["fields"]
        self.assertNotIn("correction_price", [f["name"] for f in fields])

    def test_validation_and_success_use_json_without_redirect(self):
        url = self.route("order_edit", pk=self.order.pk)
        data = {"issue_description": "UI test", "diagnostic_result": "", "internal_note": "",
            "warranty_days": "30", "estimated_work_minutes_snapshot": "-1", "correction_price": "250",
            "expected_price": "200", "correction_reason": "Test", "operation_key": str(uuid4())}
        response = self.client.post(url, data, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 422)
        self.assertIn("estimated_work_minutes_snapshot", response.json()["errors"])
        self.repair.refresh_from_db()
        self.assertEqual(self.repair.revenue, 200)
        data["estimated_work_minutes_snapshot"] = "60"
        response = self.client.post(url, data, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(self.client.post(url, data, HTTP_ACCEPT="application/json").status_code, 200)
        self.assertEqual(self.order.price_corrections.count(), 1)

    def test_annulment_json_confirm_csrf_and_master_boundary(self):
        url = self.route("order_annul", pk=self.order.pk)
        response = self.client.get(url, HTTP_ACCEPT="application/json")
        self.assertFalse(response.json()["has_parts"])
        data = {"reason": "UI test", "parts": "keep", "operation_key": str(uuid4())}
        self.assertEqual(self.client.post(url, data, HTTP_ACCEPT="application/json").status_code, 422)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.owner)
        self.assertEqual(protected.post(url, data, HTTP_ACCEPT="application/json").status_code, 403)
        self.client.force_login(self.master)
        self.assertEqual(self.client.post(url, data, HTTP_ACCEPT="application/json").status_code, 403)
        self.client.force_login(self.owner)
        data["confirmed"] = "on"
        self.assertTrue(self.client.post(url, data, HTTP_ACCEPT="application/json").json()["ok"])
