from django.core.management import BaseCommand, call_command


class Command(BaseCommand):
    help = "Очистить только тестовые фестивали и создать демонстрационные данные."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        call_command(
            "seed_demo_data",
            mode="reset",
            apply=options["apply"],
            stdout=self.stdout,
        )
