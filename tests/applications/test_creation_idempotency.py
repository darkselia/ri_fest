import pytest
from django.contrib.auth.models import Group, Permission
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from applications.models import (
    Application,
    ApplicationCreation,
    ApplicationNumberSequence,
)
from applications.services import (
    delete_application,
    save_application,
    save_organizer_application,
)
from festivals.models import Festival, OrganizerTeam
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)
from tests.applications.test_submission import payload

pytestmark = pytest.mark.django_db


def test_admin_repeated_creation_does_not_duplicate_or_overwrite(
    client, cabinet, django_user_model, settings
):
    owner, _, festival, field, _, _ = cabinet
    staff = django_user_model.objects.create_superuser(
        "creation-admin@example.invalid", "synthetic-password"
    )
    recipient = django_user_model.objects.create_superuser(
        "creation-recipient@example.invalid",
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
    client.force_login(staff)
    url = reverse("admin:applications_application_add")
    version = client.get(url, {"festival": festival.pk, "owner": owner.pk}).context[
        "version"
    ]
    data = {"version": version, f"field_{field.pk}": "Первый ответ"}
    assert client.post(url, data).status_code == 302
    app = Application.objects.get()
    deliveries = NotificationDelivery.objects.filter(event__application=app).count()
    assert deliveries == 1
    data[f"field_{field.pk}"] = "Повторный ответ"
    response = client.post(url, data)
    assert response.status_code == 302
    assert Application.objects.count() == 1
    assert ApplicationCreation.objects.count() == 1
    assert ApplicationNumberSequence.objects.get().next_number == 2
    assert app.answers.get(field=field).value == "Первый ответ"
    assert NotificationEvent.objects.filter(application=app).count() == 1
    assert (
        NotificationDelivery.objects.filter(event__application=app).count()
        == deliveries
    )


def test_legacy_creation_receipt_without_actor_still_reuses_owner_result(
    client, cabinet
):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    url = reverse("applications:new")
    assert client.post(url, data).status_code == 302
    ApplicationCreation.objects.update(actor=None)
    assert client.post(url, data).status_code == 302
    assert Application.objects.count() == ApplicationCreation.objects.count() == 1


def test_admin_separate_forms_and_validation_keep_distinct_intents(
    client, cabinet, django_user_model
):
    owner, _, festival, field, _, _ = cabinet
    staff = django_user_model.objects.create_superuser(
        "two-forms@example.invalid", "synthetic-password"
    )
    client.force_login(staff)
    url = reverse("admin:applications_application_add")
    params = {"festival": festival.pk, "owner": owner.pk}
    first = client.get(url, params).context["version"]
    second = client.get(url, params).context["version"]
    assert first != second
    invalid = client.post(url, {"version": first, f"field_{field.pk}": ""})
    assert invalid.status_code == 200
    assert invalid.context["version"] == first
    assert not ApplicationCreation.objects.exists()
    for version in (first, second):
        assert (
            client.post(
                url, {"version": version, f"field_{field.pk}": "Ответ"}
            ).status_code
            == 302
        )
    assert Application.objects.count() == ApplicationCreation.objects.count() == 2
    assert ApplicationNumberSequence.objects.get().next_number == 3


@pytest.mark.parametrize("change", ["actor", "owner", "festival"])
def test_admin_creation_receipt_checks_actor_owner_and_festival(
    client, cabinet, django_user_model, change
):
    owner, other, festival, field, _, _ = cabinet
    staff = django_user_model.objects.create_superuser(
        "receipt-admin@example.invalid", "synthetic-password"
    )
    second_staff = django_user_model.objects.create_superuser(
        "receipt-other@example.invalid", "synthetic-password"
    )
    client.force_login(staff)
    url = reverse("admin:applications_application_add")
    version = client.get(url, {"festival": festival.pk, "owner": owner.pk}).context[
        "version"
    ]
    assert (
        client.post(url, {"version": version, f"field_{field.pk}": "Ответ"}).status_code
        == 302
    )
    snapshot = signing.loads(version, salt="applications.admin")
    other_festival = Festival.objects.create(
        team=festival.team,
        name="Другой фестиваль",
        status="open",
        start_date=festival.start_date,
        end_date=festival.end_date,
        published_at=timezone.now(),
    )
    with pytest.raises(PermissionDenied):
        save_organizer_application(
            actor=second_staff if change == "actor" else staff,
            festival_id=other_festival.pk if change == "festival" else festival.pk,
            owner_id=other.pk if change == "owner" else owner.pk,
            creation_id=snapshot["creation_id"],
            data={},
        )
    assert Application.objects.count() == 1


@pytest.mark.parametrize("state", ["withdrawn", "archived", "deleted", "permission"])
def test_admin_repeated_creation_rechecks_state_and_permissions(
    client, cabinet, django_user_model, state
):
    owner, _, festival, field, _, _ = cabinet
    staff = django_user_model.objects.create_superuser(
        "repeat-state@example.invalid", "synthetic-password"
    )
    client.force_login(staff)
    url = reverse("admin:applications_application_add")
    version = client.get(url, {"festival": festival.pk, "owner": owner.pk}).context[
        "version"
    ]
    data = {"version": version, f"field_{field.pk}": "Ответ"}
    assert client.post(url, data).status_code == 302
    app = Application.objects.get()
    if state == "deleted":
        app.delete()
    elif state == "permission":
        staff.is_superuser = False
        staff.save(update_fields=["is_superuser"])
    else:
        Application.objects.filter(pk=app.pk).update(status=state)
    response = client.post(url, data)
    assert response.status_code == (
        409 if state == "deleted" else 403 if state == "permission" else 302
    )
    assert Application.objects.count() == (0 if state == "deleted" else 1)
    assert ApplicationCreation.objects.count() == 1


def test_admin_replay_requires_permission_to_view_created_application(
    client, cabinet, django_user_model
):
    owner, _, festival, field, _, _ = cabinet
    staff = django_user_model.objects.create_superuser(
        "add-only@example.invalid", "synthetic-password"
    )
    client.force_login(staff)
    url = reverse("admin:applications_application_add")
    version = client.get(url, {"festival": festival.pk, "owner": owner.pk}).context[
        "version"
    ]
    data = {"version": version, f"field_{field.pk}": "Ответ"}
    assert client.post(url, data).status_code == 302
    group = Group.objects.create(name="Только создание анкет")
    group.permissions.add(
        Permission.objects.get(
            content_type__app_label="applications", codename="add_application"
        )
    )
    festival.team = OrganizerTeam.objects.create(group=group)
    festival.save(update_fields=["team"])
    staff.groups.add(group)
    staff.is_superuser = False
    staff.save(update_fields=["is_superuser"])
    assert client.post(url, data).status_code == 403
    assert Application.objects.count() == 1


@pytest.mark.parametrize(
    "first_action,repeat_action",
    [("submit", "submit"), ("draft", "submit"), ("submit", "draft")],
)
def test_repeated_creation_returns_original_without_overwriting(
    client, cabinet, first_action, repeat_action
):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    url = reverse("applications:new")
    snapshot = client.get(url).context["form_snapshot"]
    data = payload(client, festival, field, price, option, first_action)
    data["form_snapshot"] = snapshot
    assert client.post(url, data).status_code == 302
    original = Application.objects.get()
    data["action"] = repeat_action
    data[f"field_{field.pk}"] = "Повтор не должен перезаписать ответ"
    response = client.post(url, data)
    assert response.status_code == 302
    assert Application.objects.count() == 1
    original.refresh_from_db()
    assert original.status == ("active" if first_action == "submit" else "draft")
    assert original.answers.get().value == "Вымышленный участник"
    assert NotificationEvent.objects.filter(application=original).count() == (
        first_action == "submit"
    )


def test_separate_forms_can_create_multiple_applications(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    url = reverse("applications:new")
    data = payload(client, festival, field, price, option)
    second = payload(client, festival, field, price, option)
    assert data["form_snapshot"] != second["form_snapshot"]
    assert client.post(url, data).status_code == 302
    assert client.post(url, second).status_code == 302
    assert Application.objects.count() == ApplicationCreation.objects.count() == 2


def test_invalid_input_keeps_creation_intent_for_correction(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option, "submit")
    snapshot = data["form_snapshot"]
    data[f"field_{field.pk}"] = ""
    response = client.post(reverse("applications:new"), data)
    assert response.status_code == 200
    assert response.context["form_snapshot"] == snapshot
    assert not Application.objects.exists() and not ApplicationCreation.objects.exists()
    data[f"field_{field.pk}"] = "Исправлено"
    assert client.post(reverse("applications:new"), data).status_code == 302
    assert Application.objects.count() == ApplicationCreation.objects.count() == 1


@pytest.mark.parametrize("token", ["", "invalid"])
def test_new_application_requires_signed_form(client, cabinet, token):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    data["form_snapshot"] = token
    assert client.post(reverse("applications:new"), data).status_code == 409
    assert not Application.objects.exists()


def test_deleted_draft_is_not_recreated_by_old_form(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    url = reverse("applications:new")
    assert client.post(url, data).status_code == 302
    app = Application.objects.get()
    delete_application(app.pk, actor=owner)
    assert client.post(url, data).status_code == 409
    assert not Application.objects.exists()
    assert ApplicationCreation.objects.get().application_id is None


def test_creation_token_cannot_be_used_by_another_account(client, cabinet):
    owner, other, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    client.force_login(other)
    assert client.post(reverse("applications:new"), data).status_code == 409
    assert not Application.objects.exists()


def test_retry_does_not_overwrite_later_saved_answers(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option, "submit")
    url = reverse("applications:new")
    assert client.post(url, data).status_code == 302
    app = Application.objects.get()
    _, form = save_application(
        actor=owner,
        application_id=app.pk,
        data={
            f"field_{field.pk}": "Новое сохранённое значение",
            f"field_{price.pk}": [str(option.pk)],
        },
    )
    assert form.is_valid()
    events = NotificationEvent.objects.count()
    assert client.post(url, data).status_code == 302
    assert app.answers.get().value == "Новое сохранённое значение"
    assert NotificationEvent.objects.count() == events
