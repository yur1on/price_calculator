"""PostgreSQL regression tests, including the rollback-compatible legacy routes."""
from .crm_local import *
CRM_REACT_ENABLED = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
