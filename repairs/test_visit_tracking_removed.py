"""Public traffic must never read or write the retired visit-storage table."""
from datetime import datetime, time, timedelta
from unittest.mock import patch
from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from repairs.models import (AnalyticsLink, Appointment, ModelRepairPrice, PageView,
    PhoneBrand, PhoneModel, RepairType, WorkingHour)


class RetiredVisitTrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.brand = PhoneBrand.objects.create(name='No tracking', slug='no-tracking')
        cls.phone = PhoneModel.objects.create(brand=cls.brand, name='Phone', slug='tracking-phone')
        cls.service = RepairType.objects.create(name='Screen', slug='tracking-screen')
        ModelRepairPrice.objects.create(phone_model=cls.phone, repair_type=cls.service, price=100, duration_min=60)
        day = timezone.localdate() + timedelta(days=1)
        WorkingHour.objects.create(weekday=day.weekday(), start=time(9), end=time(18))
        cls.slot = timezone.make_aware(datetime.combine(day,time(12))).isoformat()

    def test_public_gets_do_not_access_pageviews_or_create_bookings(self):
        kwargs = {'brand_slug':self.brand.slug,'model_slug':self.phone.slug,'repair_slug':self.service.slug}
        urls = ['/', '/repairs/', f'/repairs/{self.brand.slug}/',
            f'/repairs/{self.brand.slug}/{self.phone.slug}/',
            reverse('repairs:slot_select',kwargs=kwargs),
            reverse('repairs:book',kwargs=kwargs)+'?slot='+self.slot,
            '/robots.txt','/sitemap.xml','/missing-visit-test/']
        before = Appointment.objects.count()
        with patch.object(PageView,'save',side_effect=AssertionError('Visit collection must stay disabled')):
            for url in urls:
                with self.subTest(url=url), CaptureQueriesContext(connection) as queries:
                    response = self.client.get(url)
                    self.assertEqual(response.status_code,404 if url=='/missing-visit-test/' else 200)
                self.assertFalse(any('repairs_pageview' in row['sql'].lower() for row in queries),url)
        self.assertEqual(Appointment.objects.count(),before)
        self.assertEqual(PageView.objects.count(),0)

    def test_middleware_and_admin_exposure_removed_but_models_preserved(self):
        self.assertNotIn('repairs.middleware.AnalyticsMiddleware',settings.MIDDLEWARE)
        self.assertNotIn(PageView,admin.site._registry)
        self.assertNotIn(AnalyticsLink,admin.site._registry)
        self.assertIn(PageView._meta.db_table,connection.introspection.table_names())
        self.assertTrue(AnalyticsLink._meta.proxy)

    def test_retired_reporting_urls_removed(self):
        for name in ('analytics','analytics_pages','analytics_page_detail'):
            with self.subTest(name=name), self.assertRaises(NoReverseMatch):
                reverse('repairs:'+name)
        for url in ('/repairs/admin/analytics/','/repairs/admin/analytics/pages/',
                    '/repairs/admin/analytics/pages/detail/'):
            with self.subTest(url=url): self.assertEqual(self.client.get(url).status_code,404)
