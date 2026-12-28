import pytest
from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse

from applications.services import save_application, withdraw_application
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)

pytestmark = [pytest.mark.django_db, pytest.mark.postgres]


def test_event_delivery_and_rollback(cabinet, monkeypatch, settings):
    from notifications import channels

    class Channel:
        label = "Почта"

        def configured(self):
            return True

        def available(self, user):
            return True

    monkeypatch.setattr(
        channels, "CHANNELS", {"email": Channel(), "telegram": Channel()}
    )
    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        "organizer@example.invalid", "password", is_staff=True
    )
    recipient.groups.add(festival.team.group)
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type=NotificationEvent.Type.FIRST_SUBMISSION,
        channel="email",
    )
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type=NotificationEvent.Type.FIRST_SUBMISSION,
        channel="telegram",
    )
    data = {f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]}
    application, form = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    assert form.is_valid()
    event = NotificationEvent.objects.get(application=application)
    assert event.event_type == NotificationEvent.Type.FIRST_SUBMISSION
    assert set(event.deliveries.values_list("recipient_id", "channel")) == {
        (recipient.pk, "email"),
        (recipient.pk, "telegram"),
    }
    save_application(actor=owner, application_id=application.pk, data=data)
    assert NotificationEvent.objects.count() == 1
    data[f"field_{field.pk}"] = "Другое имя"
    with pytest.raises(RuntimeError), transaction.atomic():
        save_application(actor=owner, application_id=application.pk, data=data)
        raise RuntimeError("rollback")
    assert NotificationEvent.objects.count() == 1
    save_application(actor=owner, application_id=application.pk, data=data)
    withdraw_application(application.pk, actor=owner)
    assert list(
        NotificationEvent.objects.order_by("id").values_list("event_type", flat=True)
    ) == ["first_submission", "updated", "withdrawn"]
    assert NotificationDelivery.objects.count() == 2


def test_admin_hides_draft_events(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    data = {f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]}
    application, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    event = NotificationEvent.objects.get(application=application)
    admin_user = get_user_model().objects.create_superuser(
        "admin@example.invalid", "password"
    )
    client.force_login(admin_user)
    url = reverse("admin:notifications_notificationevent_change", args=[event.pk])
    assert client.get(url).status_code == 200
    application.status = "draft"
    application.save(update_fields=["status"])
    assert client.get(url).status_code == 302
    response = client.get(reverse("admin:notifications_notificationevent_changelist"))
    assert event not in response.context["cl"].queryset


def test_organizer_restores_withdrawn_application(cabinet):
    from applications.schema import schema_revision
    from applications.services import restore_organizer_application

    owner, _, festival, field, price, option = cabinet
    organizer = get_user_model().objects.create_superuser(
        "admin@example.invalid", "password"
    )
    data = {f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]}
    application, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    withdraw_application(application.pk, actor=owner)
    application.refresh_from_db()
    restored, form = restore_organizer_application(
        application.pk,
        actor=organizer,
        data=data,
        revision=schema_revision(festival),
        expected_updated_at=application.updated_at.isoformat(),
    )
    assert form.is_valid() and restored.status == "active"
    assert NotificationEvent.objects.filter(
        application=application, event_type="restored", actor=organizer
    ).exists()


def test_repeated_submission_and_delete(cabinet, monkeypatch, settings):
    from accounts.models import VKIdentity
    from applications.models import Application
    from applications.services import delete_application
    from notifications import channels

    class Channel:
        def configured(self):
            return True

        def available(self, user):
            return True

    monkeypatch.setattr(channels, "CHANNELS", {"email": Channel(), "vk": Channel()})

    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        "recipient@example.invalid", "password", is_staff=True
    )
    recipient.groups.add(festival.team.group)
    VKIdentity.objects.create(user=recipient, vk_user_id=123456)
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type="first_submission",
        channel="email",
    )
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type="repeated_submission",
        channel="vk",
    )
    data = {f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]}
    application, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    Application.objects.filter(pk=application.pk).update(status="draft")
    save_application(actor=owner, application_id=application.pk, data=data, submit=True)
    assert list(
        NotificationEvent.objects.filter(application=application)
        .order_by("id")
        .values_list("event_type", flat=True)
    ) == ["first_submission", "repeated_submission"]
    assert set(
        NotificationDelivery.objects.values_list("event__event_type", "channel")
    ) == {("first_submission", "email"), ("repeated_submission", "vk")}
    Application.objects.filter(pk=application.pk).update(status="draft")
    delete_application(application.pk, actor=owner)
    assert not NotificationEvent.objects.filter(application_id=application.pk).exists()
    assert not NotificationDelivery.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_parallel_submissions_same_team(cabinet, monkeypatch, settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections

    from festivals.models import Festival
    from notifications import channels

    class Channel:
        def configured(self):
            return True

        def available(self, user):
            return True

    monkeypatch.setattr(channels, "CHANNELS", {"email": Channel()})
    owner, other, festival, field, price, option = cabinet
    for user in (owner, other):
        user.groups.add(festival.team.group)
        NotificationSubscription.objects.create(
            user=user,
            team=festival.team,
            event_type="first_submission",
            channel="email",
        )
    second_festival = Festival.objects.create(
        team=festival.team,
        name="Второй фестиваль",
        status="open",
        start_date=festival.start_date,
        end_date=festival.end_date,
        published_at=festival.published_at,
    )
    from applications.models import FormField

    second_field = FormField.objects.create(
        festival=second_festival, field_type="text", label="Имя", is_required=True
    )
    barrier = Barrier(2)

    def submit(user_id, festival_id, data):
        close_old_connections()
        actor = get_user_model().objects.get(pk=user_id)
        barrier.wait(timeout=10)
        result, form = save_application(
            actor=actor, festival_id=festival_id, data=data, submit=True
        )
        assert form.is_valid()
        close_old_connections()
        return result.pk

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(
            submit,
            owner.pk,
            festival.pk,
            {f"field_{field.pk}": "Первый", f"field_{price.pk}": [str(option.pk)]},
        )
        second = executor.submit(
            submit, other.pk, second_festival.pk, {f"field_{second_field.pk}": "Второй"}
        )
        first.result(timeout=20)
        second.result(timeout=20)
    assert NotificationDelivery.objects.count() == 2
