from django.db import migrations, models

FIELD_TYPES = [
    ("text", "Короткий текст"),
    ("textarea", "Многострочный текст"),
    ("number", "Число"),
    ("date", "Дата"),
    ("datetime", "Дата и время"),
    ("boolean", "Флажок"),
    ("single", "Один вариант"),
    ("multi", "Несколько вариантов"),
    ("info", "Информационный блок"),
    ("service", "Платные услуги — несколько вариантов"),
    ("service1", "Платные услуги — один вариант"),
    ("datefee", "Плата по дате"),
]


class Migration(migrations.Migration):
    dependencies = [("applications", "0021_application_templates")]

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
        migrations.AddConstraint(
            model_name="formfield",
            constraint=models.CheckConstraint(
                condition=models.Q(field_type__in=[key for key, label in FIELD_TYPES]),
                name="form_field_valid_type",
            ),
        ),
    ]
