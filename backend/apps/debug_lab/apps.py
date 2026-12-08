from django.apps import AppConfig


class DebugLabConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.debug_lab"
    label = "debug_lab"

    def ready(self) -> None:
        from . import signals  # noqa: F401
