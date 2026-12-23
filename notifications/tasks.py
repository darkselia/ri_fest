from celery import shared_task

from .outbox import process_notification_outbox
from .personal import queue_festival_reminders


@shared_task(ignore_result=True)
def process_outbox():
    process_notification_outbox()


@shared_task(ignore_result=True)
def enqueue_festival_reminders():
    queue_festival_reminders()
