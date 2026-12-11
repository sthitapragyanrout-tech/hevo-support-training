"""Quiz visibility (`QuizVisibility`) and why an attempt is paused (`run_pause_reason`).

Forward: every quiz hidden until it opens today (`QuizSchedule.hidden_until_open`) gets a
`QuizVisibility` row in mode `until_open` with the same hours; every attempt paused today was
paused by an admin. Counts are printed.

Backward: the table and the field go. A quiz hidden until it opens stays so exactly (the old
columns are kept up to date alongside the new table). A quiz hidden by an admin (`manual`) has no
place in the old schema: it becomes visible; the ids are printed, so hide them again if needed
(the runbook says to show them before rolling back). Attempts paused by a hide look as if an
admin paused them, so nothing resumes them by itself.
"""

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def forward(apps, schema_editor):
    QuizSchedule = apps.get_model("progress", "QuizSchedule")
    QuizVisibility = apps.get_model("progress", "QuizVisibility")
    ActivityProgress = apps.get_model("progress", "ActivityProgress")
    copied = []
    for found in QuizSchedule.objects.filter(hidden_until_open=True).order_by("pk"):
        QuizVisibility.objects.update_or_create(
            quiz_id=found.quiz_id,
            defaults={
                "mode": "until_open",
                "show_hours_before": found.show_hours_before,
                "updated_by_id": found.updated_by_id,
            },
        )
        copied.append(found.quiz_id)
    paused = ActivityProgress.objects.filter(run_paused_at__isnull=False).update(
        run_pause_reason="admin"
    )
    print(f"\n  quiz visibility: {len(copied)} hidden-until-open quizzes copied {copied}; "
          f"{paused} paused attempts marked as paused by an admin")


def backward(apps, schema_editor):
    QuizVisibility = apps.get_model("progress", "QuizVisibility")
    manual = list(QuizVisibility.objects.filter(mode="manual").values_list("quiz_id", flat=True))
    print(f"\n  quiz visibility: {len(manual)} quizzes hidden by an admin become visible: {manual}")


class Migration(migrations.Migration):
    dependencies = [
        ("progress", "0016_module_week"),
        ("catalog", "0005_retired_activity_types"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="activityprogress",
            name="run_pause_reason",
            field=models.CharField(
                blank=True,
                choices=[("", "Not paused"), ("admin", "Paused by an admin"), ("hidden", "Quiz hidden")],
                default="",
                max_length=8,
            ),
        ),
        migrations.CreateModel(
            name="QuizVisibility",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mode", models.CharField(choices=[("shown", "Shown"), ("until_open", "Hidden until it opens"), ("manual", "Hidden by an admin")], default="shown", max_length=12)),
                ("show_hours_before", models.PositiveSmallIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("quiz", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="visibility", to="catalog.activity")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.RunPython(forward, backward),
    ]
