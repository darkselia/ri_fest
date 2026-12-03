from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("content", "0009_pageblock_image_width")]

    operations = [
        migrations.RenameField(
            model_name="pageblock",
            old_name="image_width",
            new_name="image_height",
        ),
    ]
