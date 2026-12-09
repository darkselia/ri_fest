from celery import shared_task

from .outbox import process_notification_outbox


@shared_task(ignore_result=True)
def process_outbox():
    process_notification_outbox()
