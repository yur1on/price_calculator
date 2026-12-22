from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from html import unescape
from io import BytesIO
import re
from threading import Barrier
from unittest.mock import patch

from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from repairs.models import Appointment, AppointmentItem, ModelRepairPrice, PhoneBrand, PhoneModel, ReferralPartner, RepairType, WorkingHour, WorkshopDayCapacity
from repairs.views import BOOKING_SUCCESS_TOKEN_SALT, get_available_slots
from news.models import NewsCategory, NewsImage, NewsPost


def make_uploaded_image(name: str = "test.jpg", color: str = "red") -> SimpleUploadedFile:
    buffer = BytesIO()
    Image.new("RGB", (40, 40), color=color).save(buffer, format="JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


class BookingSuccessViewTests(TestCase):
    def setUp(self):
        self.brand = PhoneBrand.objects.create(name="Apple", slug="apple")
        self.model = PhoneModel.objects.create(
            brand=self.brand,
            name="iPhone 14",
            slug="iphone-14",
            category="phone",
        )
        self.repair_type = RepairType.objects.create(
            name="Замена дисплея",
            slug="screen-repair",
            default_duration_min=60,
        )
        self.extra_repair_type = RepairType.objects.create(
            name="Замена аккумулятора",
            slug="battery-repair",
            default_duration_min=60,
        )
        ModelRepairPrice.objects.create(
            phone_model=self.model,
            repair_type=self.repair_type,
            price="100.00",
            duration_min=60,
            is_active=True,
        )
        ModelRepairPrice.objects.create(
            phone_model=self.model,
            repair_type=self.extra_repair_type,
            price="80.00",
            duration_min=60,
            is_active=True,
        )
        start = timezone.now() + timedelta(days=1)
        self.appointment = Appointment.objects.create(
            source=Appointment.Source.ONLINE,
            phone_model=self.model,
            repair_type=self.repair_type,
            start=start,
            end=start + timedelta(hours=1),
            customer_name="Иван",
            customer_phone="+375445684493",
            price_original="100.00",
            price_final="100.00",
            discount_amount="0.00",
        )

    def _token(self, appointment_id: int | None = None) -> str:
        return signing.dumps(
            {"appointment_id": appointment_id or self.appointment.id},
            salt=BOOKING_SUCCESS_TOKEN_SALT,
        )

    def test_booking_success_requires_token(self):
        response = self.client.get(
            reverse("repairs:booking_success", kwargs={"appointment_id": self.appointment.id})
        )
        self.assertEqual(response.status_code, 404)

    def test_booking_success_rejects_token_for_another_appointment(self):
        other = Appointment.objects.create(
            source=Appointment.Source.ONLINE,
            phone_model=self.model,
            repair_type=self.repair_type,
            start=self.appointment.start + timedelta(hours=2),
            end=self.appointment.end + timedelta(hours=2),
            customer_name="Петр",
            customer_phone="+375445684494",
            price_original="120.00",
            price_final="120.00",
            discount_amount="0.00",
        )
        response = self.client.get(
            reverse("repairs:booking_success", kwargs={"appointment_id": self.appointment.id}),
            {"token": self._token(other.id)},
        )
        self.assertEqual(response.status_code, 404)

    def test_booking_success_allows_valid_token(self):
        response = self.client.get(
            reverse("repairs:booking_success", kwargs={"appointment_id": self.appointment.id}),
            {"token": self._token()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Иван")

    def test_booking_success_does_not_show_extra_repairs_block(self):
        response = self.client.get(
            reverse("repairs:booking_success", kwargs={"appointment_id": self.appointment.id}),
            {"token": self._token()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Можно добавить к этой заявке")
        self.assertNotContains(response, "Если добавить к текущей записи")

    def test_referral_financial_error_is_logged_without_pii(self):
        partner = ReferralPartner.objects.create(
            name="Партнёр", code="LOGTEST", contact="+375291112233",
        )
        start = self.appointment.start + timedelta(hours=4)
        with patch("repairs.signals._available_credit", side_effect=RuntimeError("balance failed")):
            with self.assertLogs("repairs.signals", level="ERROR") as captured:
                appointment = Appointment.objects.create(
            source=Appointment.Source.ONLINE,
                    phone_model=self.model, repair_type=self.repair_type,
                    start=start, end=start + timedelta(hours=1),
                    customer_name="Лог", customer_phone="+375291112233",
                    price_original="100.00", price_final="100.00",
                )
        log = " ".join(captured.output)
        self.assertIn(f"appointment_id={appointment.pk}", log)
        self.assertIn(f"partner_id={partner.pk}", log)
        self.assertNotIn("+375291112233", log)


class BookingFormViewTests(TestCase):
    def setUp(self):
        self.brand = PhoneBrand.objects.create(name="Apple", slug="apple")
        self.model = PhoneModel.objects.create(
            brand=self.brand,
            name="iPhone 14",
            slug="iphone-14",
            category="phone",
        )
        self.repair_type = RepairType.objects.create(
            name="Замена дисплея",
            slug="screen-repair",
            default_duration_min=60,
        )
        self.extra_repair_type = RepairType.objects.create(
            name="Замена аккумулятора",
            slug="battery-repair",
            default_duration_min=60,
        )
        self.cheap_repair_type = RepairType.objects.create(
            name="Замена микрофона",
            slug="microphone-repair",
            default_duration_min=60,
        )
        self.display_original_repair_type = RepairType.objects.create(
            name="Замена дисплея оригинал",
            slug="screen-repair-original",
            default_duration_min=60,
        )
        ModelRepairPrice.objects.create(
            phone_model=self.model,
            repair_type=self.repair_type,
            price="100.00",
            duration_min=60,
            is_active=True,
        )
        ModelRepairPrice.objects.create(
            phone_model=self.model,
            repair_type=self.extra_repair_type,
            price="80.00",
            duration_min=60,
            is_active=True,
        )
        ModelRepairPrice.objects.create(
            phone_model=self.model,
            repair_type=self.cheap_repair_type,
            price="70.00",
            duration_min=60,
            is_active=True,
        )
        ModelRepairPrice.objects.create(
            phone_model=self.model,
            repair_type=self.display_original_repair_type,
            price="140.00",
            duration_min=60,
            is_active=True,
        )
        WorkingHour.objects.create(weekday=0, start="10:00", end="18:00")

    def _monday_slot(self, hour=10):
        local_now = timezone.localtime()
        days_until_monday = (7 - local_now.weekday()) % 7 or 7
        return (local_now + timedelta(days=days_until_monday)).replace(
            hour=hour, minute=0, second=0, microsecond=0,
        ).isoformat()

    def _booking_data(self, name):
        return {
            "customer_name": name,
            "customer_phone": "+375291234567",
            "referral_code": "",
            "consent": "on",
        }

    def _book_url(self):
        return reverse("repairs:book", kwargs={
            "brand_slug": self.brand.slug,
            "model_slug": self.model.slug,
            "repair_slug": self.repair_type.slug,
        })

    def test_calendar_uses_post_buttons_without_slot_links(self):
        slot = self._monday_slot()
        month = datetime.fromisoformat(slot).strftime("%Y-%m")
        response = self.client.get(reverse("repairs:slot_select", kwargs={
            "brand_slug": self.brand.slug,
            "model_slug": self.model.slug,
            "repair_slug": self.repair_type.slug,
        }), {"month": month})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'<form method="post" action="{self._book_url()}">')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, f'name="slot" value="{slot}"')
        self.assertNotContains(response, "?slot=")

    def test_more_slots_have_unique_post_values_and_can_be_booked(self):
        slot = self._monday_slot()
        calendar_url = reverse("repairs:slot_select", kwargs={
            "brand_slug": self.brand.slug,
            "model_slug": self.model.slug,
            "repair_slug": self.repair_type.slug,
        })
        response = self.client.get(calendar_url, {
            "month": datetime.fromisoformat(slot).strftime("%Y-%m"),
        })
        self.assertEqual(response.status_code, 200)
        markup = response.content.decode()
        day_id = datetime.fromisoformat(slot).strftime("%Y%m%d")
        day_markup = re.search(
            rf'<div class="chips" id="chips-{day_id}">(.*?)</div>', markup, re.S,
        ).group(1)
        values = [unescape(value) for value in re.findall(
            r'<button type="submit" class="chip slot-chip" name="slot" value="([^"]+)"',
            day_markup,
        )]
        self.assertEqual(len(values), 15)
        self.assertEqual(len(set(values)), len(values))
        self.assertIn(f'aria-controls="chips-{day_id}" aria-expanded="false" hidden', day_markup)
        self.assertIn('class="chip more"', day_markup)
        self.assertNotIn('class="chip slot-chip" hidden', day_markup)
        self.assertIn('#cal.js-enabled .chips.expanded .slot-chip{display:inline-flex}', markup)
        self.assertIn("box.classList.toggle('expanded')", markup)
        self.assertIn("const hidden = Math.max(0, box.querySelectorAll('.slot-chip').length - 6);", markup)

        seventh = values[6]
        selected = self.client.post(self._book_url(), {"slot": seventh})
        self.assertEqual(selected.status_code, 200)
        self.assertContains(selected, f'name="slot" value="{seventh}"')
        confirmed = self.client.post(self._book_url(), {
            **self._booking_data("Седьмой слот"), "booking_step": "confirm",
            "slot": seventh,
        })
        self.assertEqual(confirmed.status_code, 302)
        self.assertEqual(Appointment.objects.filter(customer_name="Седьмой слот").count(), 1)

    def test_overlapping_working_hours_do_not_repeat_available_slots(self):
        WorkingHour.objects.create(weekday=0, start=time(12), end=time(18))
        day = datetime.fromisoformat(self._monday_slot()).date()
        slots = get_available_slots(self.model, self.repair_type, days=1, start_date=day)
        self.assertEqual(len(slots), len(set(slots)))

    def test_post_slot_selection_then_confirmation_without_query_string(self):
        slot = self._monday_slot()
        selected = self.client.post(self._book_url(), {"slot": slot})
        self.assertEqual(selected.status_code, 200)
        self.assertContains(selected, 'name="booking_step" value="confirm"')
        self.assertContains(selected, f'name="slot" value="{slot}"')
        self.assertContains(selected, f'action="{self._book_url()}"')
        self.assertEqual(Appointment.objects.count(), 0)

        confirmed = self.client.post(self._book_url(), {
            **self._booking_data("Новый POST"), "booking_step": "confirm", "slot": slot,
        })
        self.assertEqual(confirmed.status_code, 302)
        self.assertEqual(Appointment.objects.filter(customer_name="Новый POST").count(), 1)

    def test_slot_selection_requires_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)
        slot = self._monday_slot()
        self.assertEqual(csrf_client.post(self._book_url(), {"slot": slot}).status_code, 403)
        calendar = csrf_client.get(reverse("repairs:slot_select", kwargs={
            "brand_slug": self.brand.slug,
            "model_slug": self.model.slug,
            "repair_slug": self.repair_type.slug,
        }))
        self.assertEqual(calendar.status_code, 200)
        token = csrf_client.cookies["csrftoken"].value
        self.assertEqual(csrf_client.post(self._book_url(), {
            "slot": slot, "csrfmiddlewaretoken": token,
        }).status_code, 200)
        self.assertEqual(Appointment.objects.count(), 0)

    def test_post_rejects_slot_that_became_busy(self):
        slot = self._monday_slot()
        self.assertEqual(self.client.post(self._book_url(), {"slot": slot}).status_code, 200)
        start = datetime.fromisoformat(slot)
        with self.settings(REPAIRS_MAX_PARALLEL_APPOINTMENTS=1):
            Appointment.objects.create(
            source=Appointment.Source.ONLINE,
                phone_model=self.model, repair_type=self.repair_type,
                start=start, end=start + timedelta(minutes=30),
                customer_name="Другой клиент", customer_phone="+375291111111",
                price_original="100", price_final="100",
            )
            response = self.client.post(self._book_url(), {
                **self._booking_data("Опоздал"), "booking_step": "confirm", "slot": slot,
            })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(customer_name="Опоздал").exists())

    def test_post_selection_rejects_expired_slot(self):
        expired = (datetime.fromisoformat(self._monday_slot()) - timedelta(days=14)).isoformat()
        response = self.client.post(self._book_url(), {"slot": expired})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Appointment.objects.count(), 0)

    def test_repeated_confirmation_does_not_create_second_appointment(self):
        slot = self._monday_slot()
        data = {**self._booking_data("Повтор"), "booking_step": "confirm", "slot": slot}
        first = self.client.post(self._book_url(), data)
        second = self.client.post(self._book_url(), data)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Appointment.objects.filter(customer_name="Повтор").count(), 1)

    def test_old_get_slot_link_and_confirmation_remain_supported(self):
        slot = self._monday_slot()
        legacy_url = f"{self._book_url()}?slot={slot}"
        self.assertEqual(self.client.get(legacy_url).status_code, 200)
        response = self.client.post(legacy_url, self._booking_data("Старая ссылка"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Appointment.objects.filter(customer_name="Старая ссылка").count(), 1)

    def test_direct_post_rejects_service_that_ends_after_working_hours(self):
        ModelRepairPrice.objects.filter(
            phone_model=self.model, repair_type=self.repair_type
        ).update(duration_min=120)
        response = self.client.post(
            reverse("repairs:book", kwargs={
                "brand_slug": self.brand.slug,
                "model_slug": self.model.slug,
                "repair_slug": self.repair_type.slug,
            }) + f"?slot={self._monday_slot(17)}",
            data=self._booking_data("Поздний POST"),
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(customer_name="Поздний POST").exists())

    def test_boundary_post_allows_service_ending_at_working_hours(self):
        ModelRepairPrice.objects.filter(
            phone_model=self.model, repair_type=self.repair_type
        ).update(duration_min=120)
        response = self.client.post(
            reverse("repairs:book", kwargs={
                "brand_slug": self.brand.slug,
                "model_slug": self.model.slug,
                "repair_slug": self.repair_type.slug,
            }) + f"?slot={self._monday_slot(16)}",
            data=self._booking_data("Граничный POST"),
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Appointment.objects.filter(customer_name="Граничный POST").exists())

    def test_booking_form_shows_extra_repairs_with_discounted_price(self):
        slot = self._monday_slot()
        response = self.client.get(
            reverse(
                "repairs:book",
                kwargs={
                    "brand_slug": self.brand.slug,
                    "model_slug": self.model.slug,
                    "repair_slug": self.repair_type.slug,
                },
            ),
            {"slot": slot},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Можно добавить к этой записи")
        self.assertContains(response, "Замена аккумулятора")
        self.assertContains(response, "80,00 BYN")
        self.assertContains(response, "50,00 BYN")
        self.assertContains(response, "Замена микрофона")
        self.assertContains(response, "70,00 BYN")
        self.assertNotContains(response, "По согласованию: не для онлайн-записи")

    def test_booking_form_hides_alternative_display_repairs(self):
        slot = self._monday_slot()
        response = self.client.get(
            reverse(
                "repairs:book",
                kwargs={
                    "brand_slug": self.brand.slug,
                    "model_slug": self.model.slug,
                    "repair_slug": self.repair_type.slug,
                },
            ),
            {"slot": slot},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Замена дисплея оригинал")

    def test_booking_form_uses_20_byn_discount_for_extra_repairs_cheaper_than_80(self):
        slot = self._monday_slot()
        response = self.client.get(
            reverse(
                "repairs:book",
                kwargs={
                    "brand_slug": self.brand.slug,
                    "model_slug": self.model.slug,
                    "repair_slug": self.repair_type.slug,
                },
            ),
            {"slot": slot},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Замена микрофона")
        self.assertContains(response, "50,00 BYN")

    def test_booking_form_post_adds_selected_extra_repairs_to_appointment(self):
        slot = self._monday_slot()
        response = self.client.post(
            reverse(
                "repairs:book",
                kwargs={
                    "brand_slug": self.brand.slug,
                    "model_slug": self.model.slug,
                    "repair_slug": self.repair_type.slug,
                },
            ) + f"?slot={slot}",
            data={
                "customer_name": "Иван",
                "customer_phone": "+375445684493",
                "referral_code": "",
                "consent": "on",
                "extra_repairs": [self.extra_repair_type.slug, self.cheap_repair_type.slug],
            },
        )
        self.assertEqual(response.status_code, 302)
        appointment = Appointment.objects.get(customer_phone="+375445684493")
        self.assertEqual(appointment.end - appointment.start, timedelta(minutes=180))
        self.assertEqual(appointment.workload_minutes, 180)
        self.assertEqual(appointment.services_count, 3)
        self.assertEqual(appointment.services_display, "Замена дисплея, Замена аккумулятора, Замена микрофона")
        self.assertEqual(str(appointment.price_original), "250.00")
        self.assertEqual(str(appointment.combo_discount_amount), "50.00")
        self.assertEqual(str(appointment.price_final), "200.00")
        self.assertEqual(
            list(appointment.items.order_by("position").values_list("repair_type__slug", flat=True)),
            [self.repair_type.slug, self.extra_repair_type.slug, self.cheap_repair_type.slug],
        )

    def test_post_rejects_service_that_ends_after_closing(self):
        price = ModelRepairPrice.objects.get(phone_model=self.model, repair_type=self.repair_type)
        price.duration_min = 120
        price.save(update_fields=["duration_min"])
        slot = datetime.fromisoformat(self._monday_slot()).replace(hour=17).isoformat()
        response = self.client.post(
            reverse("repairs:book", kwargs={
                "brand_slug": self.brand.slug,
                "model_slug": self.model.slug,
                "repair_slug": self.repair_type.slug,
            }) + f"?slot={slot}",
            data={"customer_name": "Поздно", "customer_phone": "+375291234567", "consent": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.filter(customer_name="Поздно").exists())

    def test_post_allows_service_ending_exactly_at_closing(self):
        price = ModelRepairPrice.objects.get(phone_model=self.model, repair_type=self.repair_type)
        price.duration_min = 120
        price.save(update_fields=["duration_min"])
        slot = datetime.fromisoformat(self._monday_slot()).replace(hour=16).isoformat()
        response = self.client.post(
            reverse("repairs:book", kwargs={
                "brand_slug": self.brand.slug,
                "model_slug": self.model.slug,
                "repair_slug": self.repair_type.slug,
            }) + f"?slot={slot}",
            data={"customer_name": "Граница", "customer_phone": "+375291234568", "consent": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Appointment.objects.filter(customer_name="Граница").exists())

    @patch("repairs.views.lock_day")
    @patch("repairs.views.slot_is_available", side_effect=[True, False])
    def test_booking_rechecks_capacity_after_day_lock(self, availability, lock_day):
        slot = self._monday_slot()
        response = self.client.post(
            reverse("repairs:book", kwargs={
                "brand_slug": self.brand.slug,
                "model_slug": self.model.slug,
                "repair_slug": self.repair_type.slug,
            }) + f"?slot={slot}",
            data={
                "customer_name": "Гонка", "customer_phone": "+375291234567",
                "referral_code": "", "consent": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        lock_day.assert_called_once()
        self.assertEqual(availability.call_count, 2)
        self.assertFalse(Appointment.objects.filter(customer_name="Гонка").exists())

    @override_settings(REPAIRS_MAX_PARALLEL_APPOINTMENTS=2)
    def test_post_rejects_overlap_with_two_legacy_long_repairs(self):
        start = datetime.fromisoformat(self._monday_slot(12))
        for number in range(2):
            appointment = Appointment.objects.create(
            source=Appointment.Source.ONLINE,
                phone_model=self.model, repair_type=self.repair_type,
                start=start, end=start + timedelta(minutes=30),
                customer_name=f"Старый {number}", customer_phone=f"+37529111111{number}",
                price_original="100", price_final="100",
            )
            AppointmentItem.objects.create(
                appointment=appointment, repair_type=self.repair_type,
                duration_min=120, price="100",
            )
        for minute in (30, 60, 90):
            slot = (start + timedelta(minutes=minute)).isoformat()
            response = self.client.post(self._book_url(), {
                **self._booking_data(f"Новый {minute}"),
                "booking_step": "confirm", "slot": slot,
            })
            self.assertEqual(response.status_code, 302)
            self.assertFalse(Appointment.objects.filter(customer_name=f"Новый {minute}").exists())
        self.assertEqual(self.client.post(self._book_url(), {
            **self._booking_data("В 14:00"), "booking_step": "confirm",
            "slot": (start + timedelta(hours=2)).isoformat(),
        }).status_code, 302)
        self.assertTrue(Appointment.objects.filter(customer_name="В 14:00").exists())

    def test_calendar_clamps_ancient_month_before_date_arithmetic(self):
        response = self.client.get(reverse("repairs:slot_select", kwargs={
            "brand_slug": self.brand.slug, "model_slug": self.model.slug,
            "repair_slug": self.repair_type.slug,
        }), {"month": "0001-01"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["month_start"], timezone.localdate().replace(day=1))

    def test_zero_duration_does_not_create_booking(self):
        ModelRepairPrice.objects.filter(
            phone_model=self.model, repair_type=self.repair_type,
        ).update(duration_min=0)
        self.assertEqual(self.client.post(self._book_url(), {
            **self._booking_data("Нулевая"), "booking_step": "confirm",
            "slot": self._monday_slot(),
        }).status_code, 302)
        self.assertFalse(Appointment.objects.filter(customer_name="Нулевая").exists())


@override_settings(
    REPAIRS_MAX_PARALLEL_APPOINTMENTS=1,
    WORKSHOP_DEFAULT_CAPACITY_MINUTES=720,
    WORKSHOP_DEFAULT_RESERVE_MINUTES=0,
)
class ConcurrentBookingPostgresTests(TransactionTestCase):
    def test_two_post_requests_for_last_seat_create_one_appointment(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row-level locking")

        brand = PhoneBrand.objects.create(name="Race", slug="race")
        model = PhoneModel.objects.create(brand=brand, name="Phone", slug="phone", category="phone")
        repair_type = RepairType.objects.create(name="Repair", slug="repair", default_duration_min=120)
        ModelRepairPrice.objects.create(
            phone_model=model, repair_type=repair_type, price="100", duration_min=120,
        )
        day = timezone.localdate() + timedelta(days=1)
        WorkingHour.objects.create(weekday=day.weekday(), start=time(9), end=time(18))
        WorkshopDayCapacity.objects.create(date=day, capacity_minutes=720, reserve_minutes=0)
        slot = timezone.make_aware(datetime.combine(day, time(12))).isoformat()
        url = reverse("repairs:book", args=[brand.slug, model.slug, repair_type.slug])
        barrier = Barrier(2)

        def submit(number):
            close_old_connections()
            try:
                client = Client()
                barrier.wait(timeout=10)
                response = client.post(url, {
                    "slot": slot, "booking_step": "confirm",
                    "customer_name": f"Клиент {number}",
                    "customer_phone": f"+37529111111{number}",
                    "consent": "on",
                })
                return response.status_code, response.url
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (1, 2)))
        self.assertEqual([status for status, _ in results], [302, 302])
        self.assertEqual(Appointment.objects.count(), 1)
        self.assertEqual(sum("/success/" in url for _, url in results), 1)


@override_settings(REPAIRS_MAX_PARALLEL_APPOINTMENTS=2)
class TwoChannelBookingPostgresTests(TransactionTestCase):
    def test_three_simultaneous_posts_respect_two_channels(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row-level locking")

        brand = PhoneBrand.objects.create(name="Race", slug="race")
        model = PhoneModel.objects.create(brand=brand, name="Phone", slug="phone", category="phone")
        repair_type = RepairType.objects.create(name="Repair", slug="repair", default_duration_min=120)
        ModelRepairPrice.objects.create(
            phone_model=model, repair_type=repair_type, price="100", duration_min=120,
        )
        day = timezone.localdate() + timedelta(days=1)
        WorkingHour.objects.create(weekday=day.weekday(), start=time(9), end=time(18))
        WorkshopDayCapacity.objects.create(date=day, capacity_minutes=720, reserve_minutes=0)
        slot = timezone.make_aware(datetime.combine(day, time(12))).isoformat()
        url = reverse("repairs:book", args=[brand.slug, model.slug, repair_type.slug])
        barrier = Barrier(3)

        def submit(number):
            close_old_connections()
            try:
                client = Client()
                barrier.wait(timeout=10)
                response = client.post(url, {
                    "slot": slot, "booking_step": "confirm",
                    "customer_name": f"Клиент {number}",
                    "customer_phone": f"+37529111111{number}",
                    "consent": "on",
                })
                return response.status_code, response.url
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(submit, (1, 2, 3)))
        self.assertEqual([status for status, _ in results], [302, 302, 302])
        self.assertEqual(Appointment.objects.count(), 2)
        self.assertEqual(sum("/success/" in url for _, url in results), 2)


class ContactsPageTests(TestCase):
    def test_contacts_page_uses_existing_gallery_images_only(self):
        response = self.client.get(reverse("repairs:contacts"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "img/contacts/05.jpg")
        self.assertNotContains(response, "img/contacts/06.jpg")


class SeoPagesTests(TestCase):
    def test_homepage_repair_status_card_uses_existing_route(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="home-status"', count=1)
        self.assertContains(response, 'Устройство уже в ремонте?')
        self.assertContains(response, 'Проверьте текущий статус по номеру из квитанции.')
        self.assertContains(response, 'Проверить статус')
        # Header, hero and standalone status block share the existing endpoint.
        self.assertContains(response, f'href="{reverse("repair_status")}"', count=3)

    def test_homepage_is_available(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "repairs/home.html")
        self.assertContains(response, "Ремонт телефонов и техники в Гомеле — Tehsfera")

    def test_home_structure_links_and_seo(self):
        brand = PhoneBrand.objects.create(name="Example", slug="example", logo="brands/example.webp")
        PhoneModel.objects.create(brand=brand, name="Phone", slug="example-phone", category="phone")
        response = self.client.get(reverse("home"))
        self.assertContains(response, '<h1', count=1)
        self.assertContains(response, '<link rel="canonical" href="http://testserver/">')
        self.assertContains(response, '"@type": "RepairService"')
        self.assertContains(response, 'name="robots" content="index, follow"')
        self.assertContains(response, 'href="/" aria-label="Tehsfera — на главную"')
        for category in ("phone", "tablet", "watch"):
            self.assertContains(response, f'href="/repairs/?cat={category}"')
        self.assertContains(response, 'href="/repairs/example/?cat=phone"')
        self.assertContains(response, 'alt="Ремонт Example в Гомеле"')
        for value in ('кабинет 50', 'tel:+375445684493', 'Пн–Сб 10:00–18:00', 'repairs/css/home.css'):
            self.assertContains(response, value)

    def test_catalog_category_metadata_and_canonical(self):
        for category, label in (("phone", "телефонов"), ("tablet", "планшетов"), ("watch", "смарт-часов")):
            with self.subTest(category=category):
                response = self.client.get(reverse("repairs:brand_list"), {"cat": category})
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "repairs/brand_list.html")
                heading = 'Стоимость ремонта телефонов' if category == 'phone' else f'Ремонт {label}'
                self.assertContains(response, f'<h1>{heading} в Гомеле</h1>')
                self.assertContains(response, '<h1', count=1)
                self.assertContains(response, f'<link rel="canonical" href="http://testserver/repairs/?cat={category}">')
                self.assertContains(response, f'Ремонт {label} в Гомеле. Выберите бренд и модель:')
                self.assertNotContains(response, 'repairs/css/home.css')
                self.assertNotContains(response, 'Ремонт телефонов<br>и техники')
                if category != "phone":
                    self.assertNotContains(response, '<h1>Ремонт телефонов')

    def test_brand_category_and_model_urls_are_preserved(self):
        brand = PhoneBrand.objects.create(name="Example", slug="example")
        for category, label in (("phone", "телефонов"), ("tablet", "планшетов"), ("watch", "смарт-часов")):
            model = PhoneModel.objects.create(brand=brand, name=category, slug=category, category=category)
            response = self.client.get(reverse("repairs:model_list", args=[brand.slug]), {"cat": category})
            self.assertContains(response, f'Ремонт {label} Example в Гомеле')
            self.assertContains(response, f'href="{reverse("repairs:repair_list", args=[brand.slug, model.slug])}"')

    def test_home_query_category_keeps_root_canonical(self):
        response = self.client.get(reverse("home"), {"cat": "tablet"})
        self.assertContains(response, '<link rel="canonical" href="http://testserver/">')
        self.assertTemplateUsed(response, "repairs/home.html")

    def test_robots_txt_exposes_sitemap(self):
        response = self.client.get(reverse("robots_txt"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "User-agent: *")
        self.assertContains(response, "Sitemap:")

    def test_sitemap_is_available(self):
        response = self.client.get(reverse("django.contrib.sitemaps.views.sitemap"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<urlset", html=False)


class WebpConversionTests(TestCase):
    def test_phone_brand_logo_converts_to_webp(self):
        brand = PhoneBrand.objects.create(
            name="TestBrand",
            slug="testbrand",
            logo=make_uploaded_image("brand.jpg"),
        )
        self.assertTrue(brand.logo.name.endswith(".webp"))

    def test_phone_model_image_converts_to_webp(self):
        brand = PhoneBrand.objects.create(name="Brand", slug="brand")
        model = PhoneModel.objects.create(
            brand=brand,
            name="Model 1",
            slug="model-1",
            category="phone",
            image=make_uploaded_image("model.jpg"),
        )
        self.assertTrue(model.image.name.endswith(".webp"))

    def test_news_images_convert_to_webp(self):
        category = NewsCategory.objects.create(title="Tech", slug="tech")
        post = NewsPost.objects.create(
            category=category,
            title="Post",
            slug="post",
            cover=make_uploaded_image("cover.jpg"),
            status=NewsPost.Status.DRAFT,
        )
        image = NewsImage.objects.create(
            post=post,
            position=1,
            image=make_uploaded_image("body.jpg"),
        )
        self.assertTrue(post.cover.name.endswith(".webp"))
        self.assertTrue(image.image.name.endswith(".webp"))
