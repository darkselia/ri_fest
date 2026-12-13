from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from content.models import ContentFile, PageBlock, PageVersion
from content.table_cache import ensure_table_sheets


class Command(BaseCommand):
    help = "Подготовить HTML таблиц опубликованных страниц."

    def handle(self, *args, **options):
        files = ContentFile.objects.filter(
            pageblock__version__state=PageVersion.State.PUBLISHED,
            pageblock__kind=PageBlock.Kind.TABLE,
        ).distinct()
        errors = 0
        for asset in files:
            try:
                ensure_table_sheets(asset, {})
            except ValidationError:
                errors += 1
                self.stderr.write(f"Не удалось подготовить таблицу файла #{asset.pk}.")
        if errors:
            raise CommandError(f"Не удалось подготовить таблиц: {errors}.")
        self.stdout.write(f"Проверено таблиц: {files.count()}.")
