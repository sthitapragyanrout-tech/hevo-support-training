# Gives the built-in Admin role `mark_complete` (mark a lesson complete for learners, for example when a video can't play in the tool), once.
#
# Same approach as manual_sim 0002: Django creates `Permission` rows after all migrations, so we
# create them here first. Admin only: Trainers do not get it unless an admin grants
# it in the Console. A fresh database gets the same grant from `seed_roles`. Runs once, so a later
# removal in the Console stays removed. Custom roles are never touched.

from django.contrib.auth.management import create_permissions
from django.db import migrations

CODENAME = "mark_complete"


def grant(apps, schema_editor):
    app_config = apps.get_app_config("progress")
    app_config.models_module = True  # `create_permissions` skips apps without models
    try:
        create_permissions(app_config, apps=apps, verbosity=0)
    finally:
        app_config.models_module = None
    Permission = apps.get_model("auth", "Permission")
    Role = apps.get_model("accounts", "Role")
    role = Role.objects.filter(name="admin").first()
    if role is None:
        return
    role.permissions.add(
        *Permission.objects.filter(content_type__app_label="progress", codename=CODENAME)
    )


def revoke(apps, schema_editor):
    Permission = apps.get_model("auth", "Permission")
    Role = apps.get_model("accounts", "Role")
    perms = Permission.objects.filter(content_type__app_label="progress", codename=CODENAME)
    for role in Role.objects.filter(name="admin"):
        role.permissions.remove(*perms)


class Migration(migrations.Migration):
    dependencies = [
        ("progress", "0018_marked_complete"),
        ("accounts", "0005_role_label_and_custom_roles"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
