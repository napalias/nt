"""Development settings."""

from .base import *  # noqa: F403, F401

DEBUG = True
ALLOWED_HOSTS = ["*"]

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
# EMAIL_HOST, EMAIL_PORT and the rest come from the environment (base.py, "Daily digest");
# their defaults are the Mailpit container.

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}
RATELIMIT_ENABLE = False
