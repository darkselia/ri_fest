import django.db.models.deletion
from django.db import migrations, models


def seed_settings(apps, schema_editor):
    database = schema_editor.connection.alias
    settings = (
        apps.get_model("content", "SiteSettings")
        .objects.using(database)
        .create(pk=1, name="РИ-фест")
    )
    Link = apps.get_model("content", "SiteLink")
    for position, (title, url) in enumerate(
        (
            ("Группа ВКонтакте", "https://vk.ru/ri.fest"),
            ("Telegram-чат участников", "https://t.me/+J_oZLtGqPu81OTE6"),
            ("VK-чат участников", "https://vk.me/join/AZQ1d9T6Byfbg2LPehxencDr"),
        )
    ):
        Link.objects.using(database).create(
            settings=settings,
            placement="footer",
            title=title,
            url=url,
            position=position,
        )


class Migration(migrations.Migration):
    dependencies = [("content", "0006_pageblock_table")]
    operations = [
        migrations.CreateModel(
            name="SiteSettings",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        default="РИ-фест", max_length=120, verbose_name="Название сайта"
                    ),
                ),
                (
                    "favicon",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="site_favicon",
                        to="content.contentfile",
                        verbose_name="Иконка сайта",
                    ),
                ),
                (
                    "logo",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="site_logo",
                        to="content.contentfile",
                        verbose_name="Логотип",
                    ),
                ),
            ],
            options={
                "verbose_name": "настройки сайта",
                "verbose_name_plural": "настройки сайта",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("pk", 1)), name="content_one_site_settings"
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="SiteLink",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "placement",
                    models.CharField(
                        choices=[("header", "Шапка"), ("footer", "Футер")],
                        max_length=6,
                        verbose_name="Расположение",
                    ),
                ),
                ("title", models.CharField(max_length=120, verbose_name="Название")),
                (
                    "url",
                    models.CharField(blank=True, max_length=2000, verbose_name="Адрес"),
                ),
                (
                    "position",
                    models.PositiveIntegerField(default=0, verbose_name="Порядок"),
                ),
                (
                    "visible",
                    models.BooleanField(default=True, verbose_name="Показывать"),
                ),
                (
                    "page",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="content.page",
                        verbose_name="Страница",
                    ),
                ),
                (
                    "settings",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="links",
                        to="content.sitesettings",
                    ),
                ),
            ],
            options={
                "verbose_name": "ссылка",
                "verbose_name_plural": "ссылки",
                "ordering": ("position", "pk"),
            },
        ),
        migrations.RunPython(seed_settings, migrations.RunPython.noop),
    ]
