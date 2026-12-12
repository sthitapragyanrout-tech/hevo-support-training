# Gives the built-in Trainer and Admin roles `manage_sessions` (schedule live sessions, manage
# their materials and recordings), once. Same approach as progress 0010: Django creates
# `Permission` rows after all migrations, so we create them here first. A fresh database gets the
# same grant from `seed_roles`. Runs once, so a later removal in the Console stays removed.

from django.contrib.auth.management import create_permissions
from django.db import migrations

CODENAME = "manage_sessions"
ROLES = ("trainer", "admin")


def grant(apps, schema_editor):
    app_config = apps.get_app_config("live")
    app_config.models_module = True  # `create_permissions` skips apps without models
    try:
        create_permissions(app_config, apps=apps, verbosity=0)
    finally:
        app_config.models_module = None
    Permission = apps.get_model("auth", "Permission")
    Role = apps.get_model("accounts", "Role")
    perms = list(Permission.objects.filter(content_type__app_label="live", codename=CODENAME))
    for role in Role.objects.filter(name__in=ROLES):
        role.permissions.add(*perms)


def revoke(apps, schema_editor):
    Permission = apps.get_model("auth", "Permission")
    Role = apps.get_model("accounts", "Role")
    perms = Permission.objects.filter(content_type__app_label="live", codename=CODENAME)
    for role in Role.objects.filter(name__in=ROLES):
        role.permissions.remove(*perms)


class Migration(migrations.Migration):
    dependencies = [
        ("live", "0001_initial"),
        ("accounts", "0005_role_label_and_custom_roles"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
