from django.db import migrations, models

FIELD_TYPES = [
    ("text", "Короткий текст"),
    ("textarea", "Многострочный текст"),
    ("number", "Число"),
    ("day", "Дата"),
    ("time", "Время"),
    ("datetime", "Дата и время"),
    ("boolean", "Флажок"),
    ("single", "Один вариант"),
    ("multi", "Несколько вариантов"),
    ("info", "Информационный блок"),
    ("service", "Платные услуги — несколько вариантов"),
    ("service1", "Платные услуги — один вариант"),
    ("datefee", "Плата по дате"),
]


def rename_date(apps, schema_editor):
    apps.get_model("applications", "FormField").objects.using(
        schema_editor.connection.alias
    ).filter(field_type="date").update(field_type="day")


def restore_date(apps, schema_editor):
    apps.get_model("applications", "FormField").objects.using(
        schema_editor.connection.alias
    ).filter(field_type="day").update(field_type="date")


class Migration(migrations.Migration):
    dependencies = [("applications", "0022_datetime_field")]

    operations = [
        migrations.RemoveConstraint(
            model_name="formfield", name="form_field_valid_type"
        ),
        migrations.AlterField(
            model_name="formfield",
            name="field_type",
            field=models.CharField(
                choices=FIELD_TYPES, max_length=8, verbose_name="Тип"
            ),
        ),
        migrations.RunPython(rename_date, restore_date),
        migrations.AddConstraint(
            model_name="formfield",
            constraint=models.CheckConstraint(
                condition=models.Q(field_type__in=[key for key, label in FIELD_TYPES]),
                name="form_field_valid_type",
            ),
        ),
    ]
