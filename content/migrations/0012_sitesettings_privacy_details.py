from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0011_contenttablesheet")]

    operations = [
        migrations.AddField(
            model_name="sitesettings",
            name="privacy_operator",
            field=models.CharField(
                "Оператор персональных данных", blank=True, max_length=255
            ),
        ),
        migrations.AddField(
            model_name="sitesettings",
            name="privacy_contact",
            field=models.CharField(
                "Контакт по персональным данным", blank=True, max_length=255
            ),
        ),
    ]
