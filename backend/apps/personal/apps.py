from django.apps import AppConfig


class PersonalConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.personal"
    verbose_name = "Mano žymos ir nustatymai"

    def ready(self) -> None:
        from apps.personal import signals  # noqa: F401  (connects the receivers)
