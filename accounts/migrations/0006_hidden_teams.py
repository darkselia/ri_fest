from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_user_hide_archived_festivals"),
        ("festivals", "0008_organizer_teams"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="hidden_teams",
            field=models.ManyToManyField(
                blank=True,
                editable=False,
                related_name="hidden_by",
                to="festivals.organizerteam",
            ),
        ),
    ]
