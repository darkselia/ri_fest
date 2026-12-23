from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model

from accounts.models import VKIdentity
from applications.services import save_application
from notifications.email import build_email
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)
from notifications.outbox import process_notification_outbox

pytestmark = [pytest.mark.django_db, pytest.mark.postgres]


@pytest.mark.parametrize("change", ["rebind", "unsubscribe", "lost_access"])
def test_vk_delivery_rechecks_recipient(cabinet, settings, change):
    settings.VK_GROUP_ID = 123
    settings.VK_COMMUNITY_TOKEN = "test-token"
    settings.SITE_URL = "http://localhost:8081"
    owner, _, festival, field, price, option = cabinet
    owner.first_name = "Администратор"
    owner.last_name = "Демо"
    owner.save(update_fields=["first_name", "last_name"])
    recipient = get_user_model().objects.create_superuser(
        "vkadmin@example.org", "password"
    )
    binding = VKIdentity.objects.create(
        user=recipient,
        vk_user_id=456,
    )
    subscription = NotificationSubscription.objects.create(
        user=recipient, team=festival.team, event_type="first_submission", channel="vk"
    )
    data = {
        f"field_{field.pk}": "Тестовое имя участника",
        f"field_{price.pk}": [str(option.pk)],
    }
    app, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    delivery = NotificationDelivery.objects.get(
        event__application=app, recipient=recipient, channel="vk"
    )
    assert delivery.vk_identity_id == binding.pk
    with patch("notifications.vk.send_message", return_value=(1, 1)) as send:
        process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent"
    assert send.call_args.args[2] == 456
    text = send.call_args.args[3]
    assert text.startswith("🆕 Новая анкета на фестиваль")
    assert f"Анкета №{app.pk}" in text
    assert "Дата события:" in text
    assert f"Фестиваль: {festival.name}" in text
    assert "Участник: Администратор Демо" in text
    assert f"Email: {owner.email}" in text
    assert "Тестовое имя участника" not in text
    button = send.call_args.kwargs["keyboard"]["buttons"][0][0]["action"]
    assert button == {
        "type": "open_link",
        "label": "Открыть анкету",
        "link": f"{settings.SITE_URL}/admin/applications/application/{app.pk}/change/",
    }
    assert button["link"] not in text

    delivery.status = "pending"
    delivery.dispatch = None
    delivery.save(update_fields=["status", "dispatch"])
    if change == "rebind":
        binding.delete()
        VKIdentity.objects.create(user=recipient, vk_user_id=789)
    elif change == "unsubscribe":
        subscription.delete()
    else:
        recipient.is_staff = False
        recipient.save(update_fields=["is_staff"])
    with patch("notifications.vk.send_message") as send:
        process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "skipped"
    send.assert_not_called()


@pytest.mark.parametrize("event_type", NotificationEvent.Type.values)
def test_vk_and_email_notification_fields_match(cabinet, settings, event_type):
    settings.VK_GROUP_ID = 123
    settings.VK_COMMUNITY_TOKEN = "test-token"
    settings.SITE_URL = "http://localhost:8081"
    owner, _, festival, field, price, option = cabinet
    owner.first_name = "Тестовый"
    owner.last_name = "Участник"
    owner.save(update_fields=["first_name", "last_name"])
    recipient = get_user_model().objects.create_superuser(
        "organizer@example.invalid", "synthetic-password"
    )
    binding = VKIdentity.objects.create(user=recipient, vk_user_id=456)
    app, _ = save_application(
        actor=owner,
        festival_id=festival.pk,
        data={
            f"field_{field.pk}": "Тестовая анкета",
            f"field_{price.pk}": [str(option.pk)],
        },
        submit=True,
    )
    event = NotificationEvent.objects.create(
        application=app,
        actor=owner,
        event_type=event_type,
        changes=[{"field": "Тестовое поле"}]
        if event_type == NotificationEvent.Type.UPDATED
        else [],
    )
    delivery = NotificationDelivery.objects.create(
        event=event, recipient=recipient, channel="vk", vk_identity_id=binding.pk
    )
    NotificationSubscription.objects.create(
        user=recipient, team=festival.team, event_type=event_type, channel="vk"
    )

    email = build_email([delivery])
    with patch("notifications.vk.send_message", return_value=(1, 1)) as send:
        process_notification_outbox()
    text = send.call_args.args[3]
    for field_text in (festival.name, owner.get_full_name()):
        assert field_text in text and field_text in email.body
    assert (f"Email: {owner.email}" in text) == (f"Email: {owner.email}" in email.body)
    button = send.call_args.kwargs["keyboard"]["buttons"][0][0]["action"]
    assert button["label"] == "Открыть анкету"
    assert button["link"] in email.body


def test_personal_reminder_is_deduplicated_and_checks_dates(cabinet, settings):
    from datetime import timedelta

    from django.utils import timezone

    from notifications.personal import (
        personal_delivery_allowed,
        queue_festival_reminders,
    )

    settings.SITE_URL = "http://localhost:8081"
    owner, _, festival, _, _, _ = cabinet
    owner.email_verified_at = timezone.now()
    owner.save(update_fields=["email_verified_at"])
    for _ in range(2):
        festival.applications.create(owner=owner, status="active", was_submitted=True)
    NotificationSubscription.objects.create(
        user=owner, event_type="festival_soon", channel="email"
    )
    moment = timezone.now().replace(hour=4) + timedelta(days=20)
    queue_festival_reminders(moment)
    queue_festival_reminders(moment)
    delivery = NotificationDelivery.objects.get(event__event_type="festival_soon")
    assert personal_delivery_allowed(delivery, moment)
    assert "До фестиваля осталась неделя" in build_email([delivery]).subject
    festival.start_date += timedelta(days=1)
    festival.save(update_fields=["start_date"])
    delivery.refresh_from_db()
    assert not personal_delivery_allowed(delivery, moment)


@pytest.mark.parametrize("channel", ["email", "vk"])
def test_template_change_notifies_only_when_new_errors_need_attention(
    cabinet, settings, monkeypatch, channel
):
    from datetime import timedelta

    from django.utils import timezone

    from applications.models import FormField
    from applications.schema import export_schema
    from notifications.personal import queue_schema_changes, schema_subscriber_errors

    settings.SITE_URL = "http://localhost:8081"
    owner, actor, festival, field, price, option = cabinet
    owner.email_verified_at = timezone.now()
    owner.save(update_fields=["email_verified_at"])
    app, _ = save_application(
        actor=owner,
        festival_id=festival.pk,
        data={f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]},
        submit=True,
    )
    settings.VK_GROUP_ID = 123
    settings.VK_COMMUNITY_TOKEN = "test-token"
    VKIdentity.objects.create(user=owner, vk_user_id=456)
    monkeypatch.setattr("notifications.vk.send_message", lambda *args, **kwargs: (1, 1))
    NotificationSubscription.objects.create(
        user=owner, event_type="form_changed", channel=channel
    )
    previous = schema_subscriber_errors(festival, export_schema(festival))
    queue_schema_changes(previous, festival, actor, export_schema(festival))
    assert not NotificationDelivery.objects.filter(
        event__event_type="form_changed"
    ).exists()

    FormField.objects.create(
        festival=festival, field_type="text", label="Город", is_required=True
    )
    queue_schema_changes(previous, festival, actor, export_schema(festival))
    first_edit = timezone.now()
    process_notification_outbox()
    outdated = NotificationDelivery.objects.get(event__event_type="form_changed")
    assert outdated.status == "pending"

    second_edit = first_edit + timedelta(minutes=20)
    monkeypatch.setattr("django.utils.timezone.now", lambda: second_edit)
    rows = export_schema(festival)
    previous = schema_subscriber_errors(festival, rows)
    field.label = "Укажите имя участника"
    field.save(update_fields=["label"])
    queue_schema_changes(previous, festival, actor, export_schema(festival))
    outdated.refresh_from_db()
    assert outdated.status == "skipped"

    early = first_edit + timedelta(minutes=31)
    monkeypatch.setattr("django.utils.timezone.now", lambda: early)
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(
        event__event_type="form_changed", status="pending"
    )
    assert delivery.dispatch_id is None
    due = second_edit + timedelta(minutes=30)
    monkeypatch.setattr("django.utils.timezone.now", lambda: due)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent"
    assert delivery.recipient == owner
    message = build_email([delivery])
    assert "Форма анкеты изменилась. Дополните или исправьте ответы." in message.body
    assert f"/account/applications/{app.pk}/" in message.body
