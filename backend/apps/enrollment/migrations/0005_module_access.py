"""Module access by group, with each intern's own override (`GroupModuleSetting`,
`ModuleOverride`).

Forward: every module switched off for an intern today (`ModuleExclusion`) becomes their own
"always off" override on that module's first copy, so nobody's access changes. The exclusion
rows stay: from now on they hold the result of the rules (see `rules.refresh`).

Backward: the two tables go. The exclusion rows already hold every intern's access as it is,
so nobody's access changes; what is lost is *why* (group settings and overrides). Export them
first with `manage.py dump_module_access` to enter them again later.
"""

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def _first_copy(Node, node_id, cache):
    seen = set()
    current = node_id
    while current not in seen:
        seen.add(current)
        if current in cache:
            return cache[current]
        origin = Node.objects.filter(pk=current).values_list("origin_id", flat=True).first()
        if origin is None:
            break
        current = origin
    for n in seen:
        cache[n] = current
    return current


def forward(apps, schema_editor):
    Exclusion = apps.get_model("enrollment", "ModuleExclusion")
    Override = apps.get_model("enrollment", "ModuleOverride")
    Node = apps.get_model("catalog", "ContentNode")
    cache: dict[int, int] = {}
    made = 0
    for enrollment_id, node_id in Exclusion.objects.values_list("enrollment_id", "node_id"):
        root = _first_copy(Node, node_id, cache)
        _, created = Override.objects.get_or_create(
            enrollment_id=enrollment_id, module_id=root, defaults={"available": False}
        )
        made += created
    print(f"\n  module access: {made} switched-off modules kept as interns' own settings")


def backward(apps, schema_editor):
    Setting = apps.get_model("enrollment", "GroupModuleSetting")
    Override = apps.get_model("enrollment", "ModuleOverride")
    print(
        f"\n  module access: {Setting.objects.count()} group settings and "
        f"{Override.objects.count()} interns' own settings dropped; everyone keeps the modules "
        "they have now"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("enrollment", "0004_enrollment_start_date"),
        ("catalog", "0005_retired_activity_types"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="GroupModuleSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("available", models.BooleanField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("module", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="catalog.contentnode")),
                ("program", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="module_settings", to="enrollment.program")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [models.UniqueConstraint(fields=("program", "module"), name="uniq_group_module")],
            },
        ),
        migrations.CreateModel(
            name="ModuleOverride",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("available", models.BooleanField()),
                ("set_at", models.DateTimeField(auto_now=True)),
                ("enrollment", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="module_overrides", to="enrollment.enrollment")),
                ("module", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="catalog.contentnode")),
                ("set_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [models.UniqueConstraint(fields=("enrollment", "module"), name="uniq_module_override")],
            },
        ),
        migrations.RunPython(forward, backward),
    ]
