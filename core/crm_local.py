"""Explicit local CRM acceptance environment; cannot select a remote database."""
from .settings import *
from django.core.exceptions import ImproperlyConfigured
DB_LOCAL_HOST = os.getenv("TEHSFERA_LOCAL_DB_HOST", "/tmp")
if DB_LOCAL_HOST not in {"/tmp", "localhost", "127.0.0.1"}:
    raise ImproperlyConfigured("CRM local settings permit only local PostgreSQL.")
DATABASES = {"default": {
    "ENGINE":"django.db.backends.postgresql",
    "NAME":os.getenv("TEHSFERA_LOCAL_DB_NAME","tehsfera_crm_replacement_20261209"),
    "HOST":DB_LOCAL_HOST,
    "USER":os.getenv("TEHSFERA_LOCAL_DB_USER",os.getenv("USER","yura")),
    "PORT":os.getenv("TEHSFERA_LOCAL_DB_PORT","5432"),
}}
DEBUG = True
ALLOWED_HOSTS = ["localhost","127.0.0.1","testserver"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
TELEGRAM_BOT_TOKEN = ""
TELEGRAM_ADMIN_CHAT_IDS = ""
YANDEX_METRIKA_ENABLED = False
CRM_REACT_ENABLED = True
