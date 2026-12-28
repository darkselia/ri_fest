import django.db.models.deletion
from django.db import migrations, models


def attach_legacy_rows(apps, schema_editor):
    alias = schema_editor.connection.alias
    Template = apps.get_model("applications", "ApplicationTemplate")
    applications = apps.get_model("applications", "Application").objects.using(alias)
    questions = apps.get_model("applications", "FormField").objects.using(alias)
    festival_ids = set(
        applications.order_by().values_list("festival_id", flat=True).distinct()
    )
    festival_ids.update(
        questions.order_by().values_list("festival_id", flat=True).distinct()
    )
    for festival_id in sorted(festival_ids):
        template = Template.objects.using(alias).create(
            festival_id=festival_id, name="Анкета участника"
        )
        applications.filter(festival_id=festival_id).update(template_id=template.pk)
        questions.filter(festival_id=festival_id).update(template_id=template.pk)
    if festival_ids and schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    dependencies = [
        ("applications", "0020_applicationcreation_actor"),
        ("festivals", "0010_team_permissions"),
    ]

    operations = [
        migrations.CreateModel(
            name="ApplicationTemplate",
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
                    models.CharField(max_length=255, verbose_name="Название шаблона"),
                ),
                (
                    "is_active",
                    models.BooleanField(
                        default=True, verbose_name="Виден при создании анкет"
                    ),
                ),
                (
                    "festival",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="application_templates",
                        to="festivals.festival",
                    ),
                ),
            ],
            options={
                "ordering": ("pk",),
                "verbose_name": "шаблон анкеты",
                "verbose_name_plural": "шаблоны анкет",
            },
        ),
        migrations.AddField(
            model_name="application",
            name="template",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="applications",
                to="applications.applicationtemplate",
            ),
        ),
        migrations.AddField(
            model_name="formfield",
            name="template",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="form_fields",
                to="applications.applicationtemplate",
            ),
        ),
        migrations.RunPython(attach_legacy_rows, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="application",
            name="template",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="applications",
                to="applications.applicationtemplate",
            ),
        ),
        migrations.AlterField(
            model_name="formfield",
            name="template",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="form_fields",
                to="applications.applicationtemplate",
            ),
        ),
    ]
