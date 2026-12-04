from datetime import datetime, time, timedelta

from django.core import signing
from django.test import RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone

from repairs.context_processors import public_metrika
from repairs.models import Appointment, ModelRepairPrice, PhoneBrand, PhoneModel, RepairType, WorkingHour
from repairs.views import BOOKING_SUCCESS_TOKEN_SALT


@override_settings(YANDEX_METRIKA_ENABLED=True, YANDEX_METRIKA_ID=114868943)
class PublicMetrikaTests(TestCase):
    def setUp(self):
        self.brand = PhoneBrand.objects.create(name="Test", slug="test-brand")
        self.model = PhoneModel.objects.create(
            brand=self.brand, name="Phone", slug="phone", category="phone",
        )
        self.repair = RepairType.objects.create(name="Screen", slug="screen", default_duration_min=60)
        ModelRepairPrice.objects.create(
            phone_model=self.model, repair_type=self.repair, price="100", duration_min=60,
        )
        day = timezone.localdate() + timedelta(days=1)
        WorkingHour.objects.create(weekday=day.weekday(), start=time(9), end=time(18))
        self.slot = timezone.make_aware(datetime.combine(day, time(12))).isoformat()
        self.booking_kwargs = {
            "brand_slug": self.brand.slug,
            "model_slug": self.model.slug,
            "repair_slug": self.repair.slug,
        }

    def test_counter_once_on_public_pages_and_never_on_private_routes(self):
        public_urls = [
            reverse("home"),
            reverse("repairs:brand_list"),
            reverse("repairs:model_list", args=[self.brand.slug]),
            reverse("repairs:repair_list", args=[self.brand.slug, self.model.slug]),
            reverse("repairs:slot_select", kwargs=self.booking_kwargs),
            reverse("repairs:book", kwargs=self.booking_kwargs) + "?slot=" + self.slot,
        ]
        for url in public_urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertEqual(html.count("https://mc.yandex.ru/metrika/tag.js?id=114868943"), 1)
                self.assertEqual(html.count("https://mc.yandex.ru/watch/114868943"), 1)
                self.assertLess(html.index("<body>"), html.index("<noscript>"))

        for url in (reverse("accounts:login"), reverse("repair_status")):
            with self.subTest(private=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "mc.yandex.ru")

        factory = RequestFactory()
        for url in (reverse("workbench"), reverse("crm:dashboard"), reverse("accounts:client_profile")):
            request = factory.get(url)
            request.resolver_match = resolve(url)
            self.assertIsNone(public_metrika(request)["yandex_metrika_id"])

    def test_disabled_by_default_and_environment_switch(self):
        with override_settings(YANDEX_METRIKA_ENABLED=False):
            response = self.client.get(reverse("home"))
            self.assertNotContains(response, "mc.yandex.ru")

    def test_sensitive_booking_details_are_not_sent_to_analytics(self):
        appointment = Appointment.objects.create(
            phone_model=self.model, repair_type=self.repair,
            start=datetime.fromisoformat(self.slot),
            end=datetime.fromisoformat(self.slot) + timedelta(hours=1),
            customer_name="Private Customer", customer_phone="+375291234567",
            price_original="100", price_final="100",
        )
        token = signing.dumps({"appointment_id": appointment.id}, salt=BOOKING_SUCCESS_TOKEN_SALT)
        success_url = reverse("repairs:booking_success", args=[appointment.id]) + "?token=" + token
        response = self.client.get(success_url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        counter = html.split("<!-- Yandex.Metrika counter:", 1)[1].split("<!-- /Yandex.Metrika counter -->", 1)[0]
        self.assertNotIn(token, counter)
        self.assertNotIn("Private Customer", counter)
        self.assertNotIn("+375291234567", counter)
        self.assertIn("webvisor:false, clickmap:false, ecommerce:false", counter)
        self.assertIn("trackLinks:false", counter)
        self.assertIn("url:window.tehsferaAnalyticsPageUrl", counter)
        self.assertIn("referrer:window.tehsferaAnalyticsReferrer", counter)
        self.assertIn("referrerpolicy=\"no-referrer\"", html)
        self.assertIn("page-wrap ym-hide-content", html)
        self.assertIn("tehsfera:booking-goal:", html)
        self.assertIn("sessionStorage.getItem(key)", html)
        self.assertIn("repair_booking_success", html)
        self.assertEqual(html.count("'repair_booking_success'"), 1)

        form = self.client.get(reverse("repairs:book", kwargs=self.booking_kwargs), {"slot": self.slot})
        self.assertEqual(form.status_code, 200)
        self.assertContains(form, 'id="booking-form" class="ym-hide-content"')
        self.assertContains(form, "form-control ym-disable-keys", count=3)
        self.assertNotContains(form, "'repair_booking_success'")

    def test_goals_have_no_personal_parameters_and_calendar_uses_existing_form(self):
        calendar = self.client.get(reverse("repairs:slot_select", kwargs=self.booking_kwargs))
        self.assertEqual(calendar.status_code, 200)
        self.assertContains(calendar, "tehsferaMetrikaGoal('booking_calendar_open')")
        self.assertContains(calendar, 'name="slot"')
        self.assertContains(calendar, 'method="post"')
        home = self.client.get(reverse("home"))
        self.assertContains(home, "tehsferaMetrikaGoal('phone_click')")
        self.assertContains(home, "tehsferaMetrikaGoal('messenger_click')")
