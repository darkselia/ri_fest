import pytest
from django.core import signing
from django.urls import reverse

from applications.models import Application, ApplicationCreation, FormField, FormOption
from applications.schema import schema_revision
from tests.applications.test_submission import payload

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("existing", [False, True])
def test_changed_question_preserves_input_for_copying(client, cabinet, existing):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    app = (
        Application.objects.create(owner=owner, festival=festival) if existing else None
    )
    url = (
        reverse("applications:edit", args=[app.pk])
        if app
        else reverse("applications:new")
    )
    data = payload(client, festival, field, price, option)
    data["form_snapshot"] = client.get(url).context["form_snapshot"]
    field.field_type = "number"
    field.label = "Новый вопрос"
    field.save()
    response = client.post(url, data)
    assert response.status_code == 409
    assert "Вымышленный участник" in response.context["recovery_text"]
    assert "Участник" in response.context["recovery_text"]
    assert "Ночь" in response.context["recovery_text"]
    assert not app or not app.answers.exists()


@pytest.mark.parametrize("change", ["hidden", "deleted"])
def test_removed_question_is_still_in_own_recovery(client, cabinet, change):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    if change == "deleted":
        field.delete()
    else:
        field.is_active = False
        field.save()
    response = client.post(reverse("applications:new"), data)
    assert response.status_code == 409
    assert "Участник\nВымышленный участник" in response.context["recovery_text"]
    assert not Application.objects.exists()


@pytest.mark.parametrize(
    "unavailable", ["draft", "running", "archived", "deleted", "hidden"]
)
def test_closed_or_missing_festival_keeps_own_input_without_new_questions(
    client, cabinet, unavailable
):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    if unavailable == "deleted":
        festival.form_fields.all().delete()
        festival.delete()
    elif unavailable == "hidden":
        from festivals.models import OrganizerTeam

        festival.team = OrganizerTeam.objects.get(is_test=True)
        festival.save()
    else:
        festival.status = unavailable
        if unavailable == "running":
            festival.start_date = festival.published_at.date()
        festival.save()
        FormField.objects.create(
            festival=festival, label="Новый закрытый вопрос", field_type="text"
        )
    response = client.post(reverse("applications:new"), data)
    assert response.status_code == 409
    assert "Вымышленный участник" in response.context["recovery_text"]
    assert "Новый закрытый вопрос" not in response.content.decode()
    assert not Application.objects.exists()


def test_expired_snapshot_only_labels_recovery_and_cannot_create(
    client, cabinet, monkeypatch
):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    clock = signing.time.time()
    monkeypatch.setattr("django.core.signing.time.time", lambda: clock + 3601)
    response = client.post(reverse("applications:new"), data)
    assert response.status_code == 409
    assert "Участник\nВымышленный участник" in response.context["recovery_text"]
    assert "Ночь" in response.context["recovery_text"]
    assert response.context["form_snapshot"] == ""
    assert not Application.objects.exists() and not ApplicationCreation.objects.exists()


def test_foreign_or_forged_snapshot_does_not_reveal_labels(client, cabinet):
    owner, other, festival, field, price, option = cabinet
    field.label = "Личная подпись из чужого снимка"
    field.save()
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    field.label = "Обычный вопрос"
    field.save()
    client.force_login(other)
    for token in (data["form_snapshot"], "forged"):
        response = client.post(
            reverse("applications:new"), {**data, "form_snapshot": token}
        )
        assert response.status_code == 409
        assert "Личная подпись из чужого снимка" not in response.content.decode()
        assert "Вымышленный участник" in response.context["recovery_text"]
        assert "Ночь" not in response.context["recovery_text"]
    assert not Application.objects.exists()


def test_recovery_escapes_html_and_cannot_rebase_old_snapshot(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    data[f"field_{field.pk}"] = "</textarea><script>alert(1)</script>"
    field.label = "Новый вопрос"
    field.save()
    response = client.post(reverse("applications:new"), data)
    assert response.status_code == 409
    assert response.context["form_snapshot"] == data["form_snapshot"]
    assert response.context["schema_revision"] == data["schema_revision"]
    assert "</textarea><script>alert(1)</script>" not in response.content.decode()
    data["schema_revision"] = schema_revision(festival)
    retry = client.post(reverse("applications:new"), data)
    assert retry.status_code == 409
    assert "Версия вопросов не соответствует" in retry.content.decode()
    assert not Application.objects.exists()


def test_existing_closed_form_does_not_show_new_private_questions(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    app = Application.objects.create(owner=owner, festival=festival)
    client.force_login(owner)
    url = reverse("applications:edit", args=[app.pk])
    data = payload(client, festival, field, price, option)
    data["form_snapshot"] = client.get(url).context["form_snapshot"]
    festival.status = "draft"
    festival.save()
    FormField.objects.create(
        festival=festival, field_type="text", label="Новый закрытый вопрос"
    )
    response = client.post(url, data)
    assert response.status_code == 409
    assert "Вымышленный участник" in response.context["recovery_text"]
    assert "Новый закрытый вопрос" not in response.content.decode()
    assert not app.answers.exists() and not app.service_selections.exists()


def test_recovery_keeps_old_choice_labels_and_checkbox_value(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    checkbox = FormField.objects.create(
        festival=festival, field_type="boolean", label="Нужна помощь"
    )
    choice = FormField.objects.create(
        festival=festival, field_type="multi", label="Предпочтения"
    )
    first = FormOption.objects.create(field=choice, label="Игры")
    second = FormOption.objects.create(field=choice, label="Мастер-классы")
    client.force_login(owner)
    data = payload(client, festival, field, price, option)
    data[f"field_{choice.pk}"] = [str(first.pk), str(second.pk)]
    data[f"field_{checkbox.pk}"] = "on"
    second.delete()
    response = client.post(reverse("applications:new"), data)
    assert response.status_code == 409
    assert "Предпочтения\nИгры\nМастер-классы" in response.context["recovery_text"]
    assert "Нужна помощь\nДа" in response.context["recovery_text"]
    assert not Application.objects.exists()
