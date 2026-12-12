from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    label = "accounts"

    def ready(self) -> None:
        # The sign-in receiver (see apps.accounts.signin), and the receivers that empty the
        # per-request permission cache when roles change (see apps.accounts.rbac).
        from . import signals, signin  # noqa: F401
