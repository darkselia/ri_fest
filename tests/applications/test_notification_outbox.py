from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.utils import timezone

from applications.services import save_application
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)
from notifications.outbox import process_notification_outbox

pytestmark = [pytest.mark.django_db, pytest.mark.postgres]


def setup_recipient(cabinet, settings, address="outbox@example.invalid"):
    settings.SITE_URL = "http://localhost:8081"
    settings.NOTIFICATION_UPDATE_DELAY_SECONDS = 1800
    settings.MAILERS = {
        "default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}
    }
    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        address,
        "password",
        is_staff=True,
        email_verified_at=timezone.now(),
    )
    recipient.groups.add(festival.team.group)
    for event_type in ("first_submission", "updated"):
        NotificationSubscription.objects.create(
            user=recipient, team=festival.team, event_type=event_type, channel="email"
        )
    data = {f"field_{field.pk}": "Начало", f"field_{price.pk}": [str(option.pk)]}
    app, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    return owner, field, data, app


def test_updates_wait_for_last_edit_and_list_changed_fields(cabinet, settings):
    owner, field, data, app = setup_recipient(cabinet, settings)
    process_notification_outbox()
    assert len(mail.outbox) == 1
    for value in ("Первое", "Последнее"):
        data[f"field_{field.pk}"] = value
        save_application(actor=owner, application_id=app.pk, data=data)
    events = list(
        NotificationEvent.objects.filter(
            application=app, event_type="updated"
        ).order_by("pk")
    )
    now = timezone.now()
    NotificationEvent.objects.filter(pk=events[0].pk).update(
        created_at=now - timedelta(minutes=40)
    )
    NotificationEvent.objects.filter(pk=events[1].pk).update(
        created_at=now - timedelta(minutes=20)
    )
    process_notification_outbox()
    assert len(mail.outbox) == 1
    NotificationEvent.objects.filter(pk=events[1].pk).update(
        created_at=now - timedelta(minutes=31)
    )
    process_notification_outbox()
    assert len(mail.outbox) == 2
    assert f"Изменено: {field.label}" in mail.outbox[1].body
    assert "Последнее" not in mail.outbox[1].body
    assert "Начало" not in mail.outbox[1].body
    html = mail.outbox[1].alternatives[0].content
    assert "Вы получили это письмо" in html
    assert "Изменение анкеты" in html
    assert f"<strong>{field.label}</strong>" in html
    assert "Последнее" not in html
    assert "Начало" not in html
    assert "/account/notifications/" in html
    assert "Первое" not in mail.outbox[1].body
    assert list(
        NotificationDelivery.objects.filter(event__in=events).values_list(
            "status", flat=True
        )
    ) == ["sent", "sent"]


def test_retry_after_smtp_failure(cabinet, settings, monkeypatch):
    from django.core.mail import EmailMessage

    setup_recipient(cabinet, settings)
    original = EmailMessage.send

    def fail(*args, **kwargs):
        raise OSError("secret")

    monkeypatch.setattr(EmailMessage, "send", fail)
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    delivery.refresh_from_db()
    assert delivery.status == "pending" and delivery.attempts == 1
    assert "secret" not in delivery.last_error
    delivery.dispatch.next_attempt_at = timezone.now() - timedelta(seconds=1)
    delivery.dispatch.save(update_fields=["next_attempt_at"])
    monkeypatch.setattr(EmailMessage, "send", original)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent" and delivery.attempts == 2
    assert len(mail.outbox) == 1


def test_revoked_subscription_skips_pending_delivery(cabinet, settings):
    setup_recipient(cabinet, settings)
    NotificationSubscription.objects.filter(event_type="first_submission").delete()
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    assert delivery.status == "skipped"
    assert not getattr(mail, "outbox", [])


def test_all_application_email_types_reach_mailpit(cabinet, settings):
    import json
    from urllib.parse import urlencode
    from urllib.request import urlopen
    from uuid import uuid4

    from applications.schema import schema_revision
    from applications.services import (
        restore_organizer_application,
        withdraw_application,
    )
    from content.models import ContentFile, SiteSettings

    address = f"outbox-{uuid4().hex}@example.invalid"
    owner, field, data, app = setup_recipient(cabinet, settings, address)
    owner.first_name = "Алексей"
    owner.last_name = "Морозов"
    owner.save(update_fields=["first_name", "last_name"])
    recipient = get_user_model().objects.get(email=address)
    for event_type in ("repeated_submission", "withdrawn", "restored"):
        NotificationSubscription.objects.create(
            user=recipient,
            team=app.festival.team,
            event_type=event_type,
            channel="email",
        )
    logo = ContentFile.objects.create(
        name="Логотип", original_name="logo.png", file="test/logo.png"
    )
    SiteSettings.objects.update_or_create(
        pk=1, defaults={"name": "РИ-фест", "logo": logo}
    )
    settings.MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {"host": "mailpit", "port": 1025, "timeout": 5},
        }
    }
    settings.NOTIFICATION_UPDATE_DELAY_SECONDS = 1
    process_notification_outbox()
    for value in ("Старое значение", "Новое значение"):
        data[f"field_{field.pk}"] = value
        save_application(actor=owner, application_id=app.pk, data=data)
    events = list(
        NotificationEvent.objects.filter(
            application=app, event_type="updated"
        ).order_by("pk")
    )
    start = timezone.now() - timedelta(seconds=3)
    for index, event in enumerate(events):
        NotificationEvent.objects.filter(pk=event.pk).update(
            created_at=start + timedelta(microseconds=index)
        )
    process_notification_outbox()
    app.status = "draft"
    app.save(update_fields=["status"])
    _, form = save_application(
        actor=owner, application_id=app.pk, data=data, submit=True
    )
    assert form.is_valid()
    process_notification_outbox()
    withdraw_application(app.pk, actor=owner)
    process_notification_outbox()
    app.refresh_from_db()
    organizer = get_user_model().objects.create_superuser(
        "review-organizer@example.invalid", "password"
    )
    _, form = restore_organizer_application(
        app.pk,
        actor=organizer,
        data=data,
        revision=schema_revision(app.festival),
        expected_updated_at=app.updated_at.isoformat(),
    )
    assert form.is_valid()
    process_notification_outbox()
    with urlopen(
        "http://mailpit:8025/api/v1/search?" + urlencode({"query": f"to:{address}"}),
        timeout=5,
    ) as response:
        messages = json.load(response)["messages"]
    expected = {
        "Первая отправка анкеты": "Новая анкета на фестиваль",
        "Изменения анкеты": "Дата изменения",
        "Повторная отправка анкеты": "повторно отправлена",
        "Отзыв анкеты": "Дата отзыва",
        "Восстановление участия": "Дата восстановления",
    }
    assert len(messages) == len(expected)
    for message in messages:
        with urlopen(
            f"http://mailpit:8025/api/v1/message/{message['ID']}", timeout=5
        ) as response:
            payload = json.load(response)
        action = message["Subject"].split(": ", 1)[1]
        assert expected[action] in payload["HTML"].replace("<br>", " ")
        assert "Алексей Морозов" in payload["HTML"]
        assert "Открыть анкету" in payload["HTML"]
        if action == "Изменения анкеты":
            assert field.label in payload["HTML"]
            assert all(
                value not in payload[part]
                for value in ("Старое значение", "Новое значение", "Начало")
                for part in ("HTML", "Text")
            )


@pytest.mark.django_db(transaction=True)
def test_parallel_processors_send_once(cabinet, settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections

    setup_recipient(cabinet, settings)
    barrier = Barrier(2)

    def process():
        close_old_connections()
        barrier.wait(timeout=10)
        process_notification_outbox()
        close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(process) for _ in range(2)]
        for future in futures:
            future.result(timeout=20)
    assert len(mail.outbox) == 1
    assert (
        NotificationDelivery.objects.get(event__event_type="first_submission").status
        == "sent"
    )


@pytest.mark.django_db(transaction=True)
def test_slow_smtp_does_not_block_application_edit(cabinet, settings, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.core.mail import EmailMessage
    from django.db import close_old_connections

    owner, field, data, app = setup_recipient(cabinet, settings)
    started, release = Event(), Event()
    original = EmailMessage.send

    def slow_send(message, *args, **kwargs):
        started.set()
        assert release.wait(timeout=15)
        return original(message, *args, **kwargs)

    def process():
        close_old_connections()
        try:
            process_notification_outbox()
        finally:
            close_old_connections()

    def edit():
        close_old_connections()
        try:
            data[f"field_{field.pk}"] = "Во время отправки"
            return save_application(actor=owner, application_id=app.pk, data=data)
        finally:
            close_old_connections()

    monkeypatch.setattr(EmailMessage, "send", slow_send)
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(process)
        try:
            assert started.wait(timeout=10)
            _, form = pool.submit(edit).result(timeout=5)
            assert form.is_valid()
        finally:
            release.set()
        sending.result(timeout=15)
