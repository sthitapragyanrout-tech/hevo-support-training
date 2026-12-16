from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("debug_lab", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="debuglabresult",
            name="score_sum",
            field=models.FloatField(default=0),
        ),
        migrations.AddField(
            model_name="debuglabresult",
            name="score_max",
            field=models.FloatField(default=0),
        ),
    ]
