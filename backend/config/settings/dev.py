"""Development settings."""

from .base import *  # noqa: F403, F401
from .base import APP_HOSTS, LAN_HOST

DEBUG = True
# Only the app's own names (base.py, "Who may call the app"); any other Host gets 400.
ALLOWED_HOSTS = [*APP_HOSTS, *([LAN_HOST] if LAN_HOST else [])]

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
# EMAIL_HOST, EMAIL_PORT and the rest come from the environment (base.py, "Daily digest");
# their defaults are the Mailpit container.

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}
RATELIMIT_ENABLE = False
