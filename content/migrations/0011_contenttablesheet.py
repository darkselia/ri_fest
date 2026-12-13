import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0010_rename_pageblock_image_width_to_height")]

    operations = [
        migrations.CreateModel(
            name="ContentTableSheet",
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
                ("version", models.PositiveIntegerField()),
                ("position", models.PositiveIntegerField()),
                ("title", models.CharField(max_length=255)),
                ("html", models.TextField()),
                (
                    "file",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="table_sheets",
                        to="content.contentfile",
                    ),
                ),
            ],
            options={
                "ordering": ("position",),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("file", "position"),
                        name="content_one_table_sheet_position",
                    )
                ],
            },
        ),
    ]
