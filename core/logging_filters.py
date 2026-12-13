"""Last-resort redaction for console logs, including formatted tracebacks."""

import logging
import os
import re


TELEGRAM_URL = re.compile(r"https?://api\.telegram\.org/bot[^/\s]+", re.IGNORECASE)


class SecretRedactingFormatter(logging.Formatter):
    def format(self, record):
        rendered = super().format(record)
        rendered = TELEGRAM_URL.sub("https://api.telegram.org/bot[REDACTED]", rendered)
        for name in ("TELEGRAM_BOT_TOKEN", "DB_PASSWORD", "DJANGO_SECRET_KEY"):
            value = os.getenv(name, "")
            if value:
                rendered = rendered.replace(value, "[REDACTED]")
        return rendered
