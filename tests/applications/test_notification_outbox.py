import logging
import smtplib
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.utils import timezone

from applications.services import save_application, withdraw_application
from notifications.models import (
    NotificationDelivery,
    NotificationDispatch,
    NotificationEvent,
    NotificationSubscription,
)
from notifications.outbox import process_notification_outbox

pytestmark = [pytest.mark.django_db, pytest.mark.postgres]


def setup_recipient(cabinet, settings, address="outbox@example.invalid", *, age=True):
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
    if age:
        age_activation(app, NotificationEvent.Type.FIRST_SUBMISSION)
    return owner, field, data, app


def age_activation(app, event_type):
    event = NotificationEvent.objects.filter(
        application=app, event_type=event_type
    ).latest("pk")
    NotificationEvent.objects.filter(pk=event.pk).update(
        created_at=timezone.now() - timedelta(minutes=31)
    )


def test_quick_withdrawal_cancels_activation_and_pending_changes(
    cabinet, settings, monkeypatch
):
    owner, field, data, app = setup_recipient(cabinet, settings, age=False)
    submitted = NotificationDelivery.objects.get(event__application=app)
    NotificationSubscription.objects.create(
        user=submitted.recipient,
        team=app.festival.team,
        event_type="withdrawn",
        channel="email",
    )
    base = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: base + timedelta(minutes=29))
    data[f"field_{field.pk}"] = "Исправленный ответ"
    save_application(actor=owner, application_id=app.pk, data=data)
    process_notification_outbox()
    assert not getattr(mail, "outbox", [])
    withdraw_application(app.pk, actor=owner)
    monkeypatch.setattr(timezone, "now", lambda: base + timedelta(hours=2))
    process_notification_outbox()
    assert NotificationEvent.objects.filter(
        application=app, event_type="withdrawn"
    ).exists()
    assert list(
        NotificationDelivery.objects.filter(event__application=app)
        .order_by("pk")
        .values_list("event__event_type", "status")
    ) == [("first_submission", "skipped"), ("updated", "skipped")]
    assert not getattr(mail, "outbox", [])


def test_activation_waits_until_boundary_and_later_withdrawal_is_delivered(
    cabinet, settings, monkeypatch
):
    owner, _, _, app = setup_recipient(cabinet, settings, age=False)
    submitted = NotificationDelivery.objects.get(event__application=app)
    NotificationSubscription.objects.create(
        user=submitted.recipient,
        team=app.festival.team,
        event_type="withdrawn",
        channel="email",
    )
    base = timezone.now()
    # The older scheduler may already have assigned this delivery to a dispatch.
    submitted.dispatch = NotificationDispatch.objects.create(next_attempt_at=base)
    submitted.save(update_fields=["dispatch"])
    monkeypatch.setattr(
        timezone, "now", lambda: base + timedelta(minutes=30, microseconds=-1)
    )
    process_notification_outbox()
    assert not getattr(mail, "outbox", [])
    monkeypatch.setattr(timezone, "now", lambda: base + timedelta(minutes=30))
    withdraw_application(app.pk, actor=owner)
    process_notification_outbox()
    assert len(mail.outbox) == 2
    assert "Статус при событии: Активна" in mail.outbox[0].body
    assert "Статус при событии: Отозвана" in mail.outbox[1].body
    for body in (mail.outbox[0].body, mail.outbox[0].alternatives[0].content):
        assert "01.01.2030, 07:00 (Asia/Krasnoyarsk)" in body


def test_returning_festival_to_draft_cancels_email_before_resubmission(
    cabinet, settings
):
    from festivals.services import (
        festival_action_preview,
        publish_festival,
        unpublish_festival,
    )

    owner, _, data, app = setup_recipient(cabinet, settings, age=False)
    actor = get_user_model().objects.create_superuser(
        "cancel@example.invalid", "password"
    )
    first = NotificationDelivery.objects.get(event__application=app)
    NotificationSubscription.objects.create(
        user=first.recipient,
        team=app.festival.team,
        event_type="repeated_submission",
        channel="email",
    )
    token = festival_action_preview(app.festival_id, actor=actor, action="unpublish")[
        "confirmation"
    ]
    unpublish_festival(app.festival_id, actor=actor, confirmation=token)
    publish_festival(app.festival_id, actor=actor)
    save_application(actor=owner, application_id=app.pk, data=data, submit=True)
    first.refresh_from_db()
    assert first.status == "skipped"
    process_notification_outbox()
    assert not getattr(mail, "outbox", [])
    age_activation(app, NotificationEvent.Type.REPEATED_SUBMISSION)
    process_notification_outbox()
    assert len(mail.outbox) == 1
    assert "Повторная отправка анкеты" in mail.outbox[0].subject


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
    assert "Результат отправки неизвестен" in delivery.last_error
    assert "secret" not in delivery.last_error
    delivery.dispatch.next_attempt_at = timezone.now() - timedelta(seconds=1)
    delivery.dispatch.save(update_fields=["next_attempt_at"])
    monkeypatch.setattr(EmailMessage, "send", original)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent" and delivery.attempts == 2
    assert len(mail.outbox) == 1


def test_continuous_edits_wait_for_quiet_period(cabinet, settings, monkeypatch):
    owner, field, data, app = setup_recipient(cabinet, settings)
    process_notification_outbox()
    start = timezone.now() - timedelta(hours=4)
    for index in range(7):
        data[f"field_{field.pk}"] = f"Правка {index}"
        save_application(actor=owner, application_id=app.pk, data=data)
        event_at = start + timedelta(minutes=index * 20)
        event = NotificationEvent.objects.filter(
            application=app, event_type="updated"
        ).latest("pk")
        NotificationEvent.objects.filter(pk=event.pk).update(created_at=event_at)
        with monkeypatch.context() as clock:
            clock.setattr(timezone, "now", lambda: event_at + timedelta(minutes=19))
            process_notification_outbox()
        assert len(mail.outbox) == 1

    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: event_at + timedelta(minutes=30))
        process_notification_outbox()
    assert len(mail.outbox) == 2
    deliveries = NotificationDelivery.objects.filter(
        event__application=app, event__event_type="updated", status="sent"
    )
    assert deliveries.count() == 7
    assert deliveries.values("dispatch_id").distinct().count() == 1


def test_large_deferred_group_does_not_block_later_ready_delivery(cabinet, settings):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from notifications.outbox import prepare_dispatches

    owner, _, _, app = setup_recipient(cabinet, settings)
    initial = NotificationDelivery.objects.get(event__application=app)
    recipient = initial.recipient
    initial.delete()
    events = NotificationEvent.objects.bulk_create(
        [
            NotificationEvent(application=app, actor=owner, event_type="updated")
            for _ in range(1000)
        ]
    )
    NotificationDelivery.objects.bulk_create(
        [
            NotificationDelivery(event=event, recipient=recipient, channel="email")
            for event in events
        ]
    )
    ready_event = NotificationEvent.objects.create(
        application=app, actor=owner, event_type="withdrawn"
    )
    ready = NotificationDelivery.objects.create(
        event=ready_event, recipient=recipient, channel="email"
    )
    plan = (
        NotificationDelivery.objects.filter(status="pending", dispatch__isnull=True)
        .order_by("event__created_at", "pk")
        .explain(analyze=True, buffers=True)
    )
    assert "Execution Time" in plan
    with CaptureQueriesContext(connection) as queries:
        assert prepare_dispatches(timezone.now(), limit=1) == 1
    ready.refresh_from_db()
    assert ready.dispatch_id
    assert (
        NotificationDelivery.objects.filter(
            event__in=events, dispatch__isnull=True
        ).count()
        == 1000
    )
    assert len(queries) < 30


def test_outbox_logs_actual_outcomes_without_personal_data(cabinet, settings, caplog):
    setup_recipient(cabinet, settings)
    with caplog.at_level(logging.INFO, logger="notifications.outbox"):
        process_notification_outbox()
    message = next(
        record.getMessage()
        for record in caplog.records
        if "oldest_seconds=" in record.getMessage()
    )
    assert "sent=1" in message and "retry=0" in message
    assert "locked=0" in message and "outbox@example.invalid" not in message


def test_selecting_recipients_uses_batched_queries(cabinet, settings):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from notifications.services import record_event

    owner, _, _, app = setup_recipient(cabinet, settings)
    first = NotificationDelivery.objects.get(event__application=app).recipient
    recipients = [first]
    for index in range(7):
        user = get_user_model().objects.create_user(
            f"batch-{index}@example.invalid",
            is_staff=True,
            email_verified_at=timezone.now(),
        )
        user.groups.add(app.festival.team.group)
        NotificationSubscription.objects.create(
            user=user, team=app.festival.team, event_type="updated", channel="email"
        )
        recipients.append(user)
    with CaptureQueriesContext(connection) as single_queries:
        record_event(app, owner, "updated", recipients[:1])
    with CaptureQueriesContext(connection) as multiple_queries:
        event = record_event(app, owner, "updated", recipients)
    assert event.deliveries.count() == len(recipients)
    assert len(multiple_queries) == len(single_queries)


def test_delivery_admin_reads_dispatch_in_same_query(
    cabinet, settings, django_assert_num_queries
):
    from django.contrib import admin
    from django.test import RequestFactory

    from notifications.admin import NotificationDeliveryAdmin
    from notifications.outbox import prepare_dispatches

    _, _, _, app = setup_recipient(cabinet, settings)
    assert prepare_dispatches(timezone.now()) == 1
    request = RequestFactory().get("/admin/notifications/notificationdelivery/")
    request.user = get_user_model().objects.create_superuser(
        "log-admin@example.invalid"
    )
    model_admin = NotificationDeliveryAdmin(NotificationDelivery, admin.site)
    with django_assert_num_queries(1):
        rows = list(model_admin.get_queryset(request).filter(event__application=app))
        assert rows[0].dispatch_id
        assert model_admin.next_attempt(rows[0]) is not None


@pytest.mark.parametrize(
    "error, expected_status",
    [
        (smtplib.SMTPDataError(451, b"temporary"), "pending"),
        (smtplib.SMTPDataError(550, b"permanent"), "failed"),
        (
            smtplib.SMTPRecipientsRefused(
                {"outbox@example.invalid": (550, b"unknown")}
            ),
            "failed",
        ),
    ],
)
def test_smtp_rejection_follows_retry_policy(
    cabinet, settings, monkeypatch, error, expected_status
):
    from django.core.mail import EmailMessage

    setup_recipient(cabinet, settings)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(EmailMessage, "send", fail)
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    assert delivery.status == expected_status and delivery.attempts == 1
    assert "example.invalid" not in delivery.last_error

    for _ in range(3):
        delivery.dispatch.next_attempt_at = timezone.now() - timedelta(seconds=1)
        delivery.dispatch.save(update_fields=["next_attempt_at"])
        process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "failed"
    assert delivery.attempts == (3 if expected_status == "pending" else 1)


def test_next_outbox_run_retries_mail_after_database_rollback(
    cabinet, settings, monkeypatch
):
    from django.db import OperationalError

    setup_recipient(cabinet, settings)
    original_save = NotificationDispatch.save

    def fail_after_send(dispatch, *args, **kwargs):
        if dispatch.status == "sent":
            assert len(mail.outbox) == 1
            raise OperationalError("simulated failure before commit")
        return original_save(dispatch, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(NotificationDispatch, "save", fail_after_send)
        with pytest.raises(OperationalError):
            process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    assert delivery.status == delivery.dispatch.status == "pending"
    assert delivery.attempts == delivery.dispatch.attempts == 0
    assert len(mail.outbox) == 1

    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent"
    assert len(mail.outbox) == 2
    assert (
        mail.outbox[0].extra_headers["Message-ID"]
        == mail.outbox[1].extra_headers["Message-ID"]
    )


def test_revoked_subscription_skips_pending_delivery(cabinet, settings):
    setup_recipient(cabinet, settings)
    NotificationSubscription.objects.filter(event_type="first_submission").delete()
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    assert delivery.status == "skipped"
    assert not getattr(mail, "outbox", [])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "change",
    [
        "subscription",
        "email",
        "team",
        "owner_deleted",
        "recipient_deleted",
        "recipient_deleted_during_check",
    ],
)
def test_access_is_rechecked_after_initial_loading(
    cabinet, settings, monkeypatch, change
):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    from accounts.services import delete_account
    from festivals.models import OrganizerTeam
    from notifications import outbox
    from notifications.models import NotificationDispatch

    owner, _, _, app = setup_recipient(cabinet, settings)
    delivery = NotificationDelivery.objects.get(event__application=app)
    recipient_id, owner_id, festival_id = (
        delivery.recipient_id,
        owner.pk,
        app.festival_id,
    )
    original_allowed = outbox.allowed
    changed = False

    def alter_access():
        close_old_connections()
        try:
            users = get_user_model().objects
            if change == "subscription":
                NotificationSubscription.objects.filter(
                    user_id=recipient_id, event_type="first_submission"
                ).delete()
            elif change == "email":
                users.filter(pk=recipient_id).update(
                    email="new-address@example.invalid"
                )
            elif change == "team":
                other = OrganizerTeam.objects.exclude(pk=app.festival.team_id).first()
                type(app.festival).objects.filter(pk=festival_id).update(team=other)
            elif change == "owner_deleted":
                user = users.get(pk=owner_id)
                delete_account(owner_id, actor=user, password="synthetic-password")
            else:
                user = users.get(pk=recipient_id)
                delete_account(recipient_id, actor=user, password="password")
        finally:
            close_old_connections()

    def change_after_first_check(item):
        nonlocal changed
        result = original_allowed(item)
        if result and not changed:
            changed = True
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(alter_access).result(timeout=5)
        return result and change != "recipient_deleted_during_check"

    monkeypatch.setattr(outbox, "allowed", change_after_first_check)
    process_notification_outbox()
    assert changed
    dispatch = NotificationDispatch.objects.get()
    if change == "email":
        assert dispatch.status == "sent"
        assert mail.outbox[0].to == ["new-address@example.invalid"]
    else:
        assert dispatch.status == "skipped"
        assert not getattr(mail, "outbox", [])
        if not change.startswith("recipient_deleted"):
            delivery.refresh_from_db()
            assert delivery.status == "skipped"


def test_all_application_email_types_reach_mailpit(cabinet, settings):
    import json
    from urllib.parse import urlencode
    from urllib.request import urlopen
    from uuid import uuid4

    from applications.schema import schema_revision
    from applications.services import restore_organizer_application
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
    age_activation(app, NotificationEvent.Type.REPEATED_SUBMISSION)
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
    age_activation(app, NotificationEvent.Type.RESTORED)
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
