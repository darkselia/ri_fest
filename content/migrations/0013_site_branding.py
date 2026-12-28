from django.db import migrations, models


def update_legacy_defaults(apps, schema_editor):
    database = schema_editor.connection.alias
    sites = apps.get_model("content", "SiteSettings").objects.using(database)
    unbranded = sites.filter(pk=1, name="РИ-фест", logo__isnull=True)
    if unbranded.exists():
        links = apps.get_model("content", "SiteLink").objects.using(database)
        for title, url in (
            ("Группа ВКонтакте", "https://vk.ru/ri.fest"),
            ("Telegram-чат участников", "https://t.me/+J_oZLtGqPu81OTE6"),
            ("VK-чат участников", "https://vk.me/join/AZQ1d9T6Byfbg2LPehxencDr"),
        ):
            links.filter(
                settings_id=1, placement="footer", title=title, url=url
            ).update(visible=False)
        unbranded.update(name="Название сайта")
    sites.filter(pk=1, name="РИ-фест", logo__isnull=False).update(
        title="Сибирский фестиваль ролевых игр"
    )


class Migration(migrations.Migration):
    dependencies = [("content", "0012_sitesettings_privacy_details")]

    operations = [
        migrations.AlterField(
            model_name="sitesettings",
            name="name",
            field=models.CharField(
                "Название сайта", default="Название сайта", max_length=120
            ),
        ),
        migrations.AddField(
            model_name="sitesettings",
            name="title",
            field=models.CharField("Титул", default="Добро пожаловать", max_length=160),
        ),
        migrations.RunPython(update_legacy_defaults, migrations.RunPython.noop),
    ]
