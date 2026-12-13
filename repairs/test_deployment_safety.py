import logging
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from repairs.models import PageView
from core.logging_filters import SecretRedactingFormatter


class InternalAnalyticsDisabledTests(TestCase):
    def test_public_get_does_not_create_pageview(self):
        self.assertNotIn("repairs.middleware.AnalyticsMiddleware", settings.MIDDLEWARE)
        before = PageView.objects.count()
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PageView.objects.count(), before)

    def test_log_formatter_redacts_telegram_url_and_password(self):
        formatter = SecretRedactingFormatter("%(message)s")
        record = logging.LogRecord(
            "test", logging.ERROR, __file__, 1,
            "POST https://api.telegram.org/bot123456:secret/sendMessage password=%s",
            ("private-password",), None,
        )
        with patch.dict("os.environ", {"DB_PASSWORD": "private-password"}):
            rendered = formatter.format(record)
        self.assertNotIn("123456:secret", rendered)
        self.assertNotIn("private-password", rendered)
