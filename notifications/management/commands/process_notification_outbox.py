from django.core.management.base import BaseCommand

from notifications.outbox import process_notification_outbox


class Command(BaseCommand):
    help = "Обработать очередь уведомлений."

    def handle(self, *args, **options):
        self.stdout.write(str(process_notification_outbox()))
