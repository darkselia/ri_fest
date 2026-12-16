import pytest
from django.urls import reverse

from applications.models import Application, ApplicationCreation
from applications.services import delete_application, save_application
from notifications.models import NotificationEvent
from tests.applications.test_submission import payload

pytestmark = pytest.mark.django_db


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
