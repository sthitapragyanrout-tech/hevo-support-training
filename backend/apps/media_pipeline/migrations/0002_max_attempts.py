from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("media_pipeline", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="mediaasset",
            name="max_attempts",
            # Null: the MEDIA_MAX_ATTEMPTS setting, as every existing row behaved.
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
