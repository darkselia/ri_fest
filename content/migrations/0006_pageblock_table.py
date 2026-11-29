from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("content", "0005_convert_markdown_to_html")]

    operations = [
        migrations.AlterField(
            model_name="pageblock",
            name="kind",
            field=models.CharField(
                choices=[
                    ("text", "Текст"),
                    ("image", "Изображение"),
                    ("file", "Файл"),
                    ("table", "Таблица"),
                    ("festival", "Фестиваль"),
                ],
                max_length=10,
            ),
        ),
    ]
