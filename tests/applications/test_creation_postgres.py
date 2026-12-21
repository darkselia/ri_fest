from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from django.db import close_old_connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.models import (
    Application,
    ApplicationCreation,
    ApplicationNumberSequence,
)
from applications.schema import schema_revision
from applications.services import ApplicationAlreadyCreated, save_application
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_parallel_admin_posts_create_one_application(
    cabinet, django_user_model, settings
):
    owner, _, festival, field, _, _ = cabinet
    staff = django_user_model.objects.create_superuser(
        "parallel-admin@example.invalid", "synthetic-password"
    )
    recipient = django_user_model.objects.create_superuser(
        "parallel-recipient@example.invalid",
        "synthetic-password",
        email_verified_at=timezone.now(),
    )
    settings.SITE_URL = "https://example.invalid"
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type=NotificationEvent.Type.FIRST_SUBMISSION,
        channel="email",
    )
    clients = [Client(), Client()]
    for client in clients:
        client.force_login(staff)
    url = reverse("admin:applications_application_add")
    version = (
        clients[0]
        .get(url, {"festival": festival.pk, "owner": owner.pk})
        .context["version"]
    )
    barrier = Barrier(2)

    def post(index):
        close_old_connections()
        try:
            barrier.wait(timeout=15)
            response = clients[index].post(
                url, {"version": version, f"field_{field.pk}": "Участник"}
            )
            return response.status_code, response.get("Location")
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(post, [0, 1]))
    assert results[0] == results[1]
    assert results[0][0] == 302
    assert Application.objects.count() == ApplicationCreation.objects.count() == 1
    app = Application.objects.get()
    assert app.number == 1
    assert ApplicationNumberSequence.objects.get().next_number == 2
    assert NotificationEvent.objects.filter(application=app).count() == 1
    assert NotificationDelivery.objects.filter(event__application=app).count() == 1


@pytest.mark.parametrize("actions", [(False, False), (True, True), (False, True)])
def test_concurrent_creation_consumes_one_intent(cabinet, actions):
    owner, _, festival, field, price, option = cabinet
    barrier = Barrier(2)
    key = uuid4()

    def send(submit):
        close_old_connections()
        try:
            barrier.wait(timeout=15)
            app, form = save_application(
                actor=owner,
                festival_id=festival.pk,
                creation_id=key,
                data={
                    f"field_{field.pk}": "Участник",
                    f"field_{price.pk}": [str(option.pk)],
                },
                submit=submit,
            )
            assert form.is_valid(), form.errors
            return "created", app.pk
        except ApplicationAlreadyCreated as result:
            return "reused", result.application_id
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, actions))
    assert sorted(result[0] for result in results) == ["created", "reused"]
    assert len({result[1] for result in results}) == 1
    assert Application.objects.count() == ApplicationCreation.objects.count() == 1
    app = Application.objects.get()
    assert NotificationEvent.objects.filter(application=app).count() == (
        app.status == "active"
    )


@pytest.mark.parametrize("actions", [("submit", "submit"), ("draft", "submit")])
def test_parallel_http_posts_create_one_application(cabinet, actions):
    owner, _, festival, field, price, option = cabinet
    clients = [Client(), Client()]
    for client in clients:
        client.force_login(owner)
    url = reverse("applications:new")
    snapshot = clients[0].get(url, {"festival": festival.pk}).context["form_snapshot"]
    barrier = Barrier(2)

    def post(index):
        close_old_connections()
        try:
            barrier.wait(timeout=15)
            return (
                clients[index]
                .post(
                    url,
                    {
                        "festival": festival.pk,
                        "schema_revision": schema_revision(festival),
                        "form_snapshot": snapshot,
                        "action": actions[index],
                        f"field_{field.pk}": "Один участник",
                        f"field_{price.pk}": [str(option.pk)],
                    },
                )
                .status_code
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(post, [0, 1])) == [302, 302]
    assert Application.objects.count() == ApplicationCreation.objects.count() == 1
    app = Application.objects.get()
    assert NotificationEvent.objects.filter(application=app).count() == (
        app.status == "active"
    )
