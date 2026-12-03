from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0008_site_settings_permissions")]

    operations = [
        migrations.AddField(
            model_name="pageblock",
            name="image_width",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
