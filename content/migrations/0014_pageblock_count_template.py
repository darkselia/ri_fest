import django.db.models.deletion
from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def attach_legacy_counters(apps, schema_editor):
    alias = schema_editor.connection.alias
    templates = apps.get_model("applications", "ApplicationTemplate").objects.using(
        alias
    )
    PageBlock = apps.get_model("content", "PageBlock")
    PageBlock.objects.using(alias).filter(
        kind="festival", festival_id__isnull=False
    ).update(
        count_template_id=Subquery(
            templates.filter(festival_id=OuterRef("festival_id"))
            .order_by("pk")
            .values("pk")[:1]
        )
    )


class Migration(migrations.Migration):
    dependencies = [
        ("applications", "0021_application_templates"),
        ("content", "0013_site_branding"),
    ]

    operations = [
        migrations.AddField(
            model_name="pageblock",
            name="count_template",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                to="applications.applicationtemplate",
                verbose_name="Шаблон для подсчёта анкет",
            ),
        ),
        migrations.RunPython(attach_legacy_counters, migrations.RunPython.noop),
    ]
