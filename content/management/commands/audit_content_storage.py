from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from content.models import ContentFile


class Command(BaseCommand):
    help = "Найти файлы без записи в библиотеке, ничего не удаляя."

    def add_arguments(self, parser):
        parser.add_argument("--min-age-hours", type=int, default=1)

    def handle(self, *args, **options):
        hours = options["min_age_hours"]
        if hours < 1:
            raise CommandError("Минимальный возраст должен быть не менее часа.")
        cutoff = timezone.now() - timedelta(hours=hours)
        storage = ContentFile._meta.get_field("file").storage
        names = set(ContentFile.objects.values_list("file", flat=True))
        pending = [""] if storage.exists("") else []
        orphans = []
        while pending:
            prefix = pending.pop()
            directories, files = storage.listdir(prefix)
            for directory in directories:
                pending.append(f"{prefix}/{directory}".lstrip("/"))
            for filename in files:
                name = f"{prefix}/{filename}".lstrip("/")
                try:
                    old_enough = storage.get_modified_time(name) < cutoff
                except FileNotFoundError:
                    continue
                if (
                    name not in names
                    and old_enough
                    and not ContentFile.objects.filter(file=name).exists()
                ):
                    orphans.append(name)
        for name in sorted(orphans):
            self.stdout.write(name)
        self.stdout.write(
            f"Файлов без записи: {len(orphans)}. Удаление не выполнялось."
        )
