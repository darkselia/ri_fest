from io import BytesIO

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from openpyxl import load_workbook

from applications.models import Application, ApplicationAnswer, FeePeriod, FormField
from applications.schema import (
    prepare_templates,
    template_catalog_revision,
    template_editor_data,
    write_templates,
)
from applications.services import save_application
from billing.calculator import calc_application_total
from content.models import PageBlock
from content.views import prepare_blocks

pytestmark = pytest.mark.django_db


def test_template_must_be_selected_and_has_its_own_questions(client, cabinet):
    owner, _, festival, participant_question, _, _ = cabinet
    fee = FormField.objects.create(
        festival=festival,
        template=participant_question.template,
        field_type="datefee",
        label="Взнос участника",
    )
    FeePeriod.objects.create(field=fee, amount="950")
    event = festival.application_templates.create(name="Заявка мероприятия")
    question = FormField.objects.create(
        festival=festival,
        template=event,
        field_type="text",
        label="Название мероприятия",
    )
    client.force_login(owner)
    url = reverse("applications:new")
    first = client.get(url, {"festival": festival.pk})
    assert first.context.get("form") is None
    chosen = client.get(url, {"festival": festival.pk, "template": event.pk})
    assert set(chosen.context["form"].fields) == {f"field_{question.pk}"}
    saved = client.post(
        url,
        {
            "festival": festival.pk,
            "template": event.pk,
            "schema_revision": chosen.context["schema_revision"],
            "form_snapshot": chosen.context["form_snapshot"],
            "action": "submit",
            f"field_{question.pk}": "Мастерская",
        },
    )
    assert saved.status_code == 302
    application = Application.objects.get()
    assert application.template == event
    assert application.answers.get().field == question
    assert calc_application_total(application)["total"] == 0
    assert not application.answers.filter(field=participant_question).exists()
    assert Application.objects.count() == 1


def test_hidden_template_draft_can_be_saved_but_cannot_be_submitted(cabinet, client):
    owner, _, festival, question, _, _ = cabinet
    application = Application.objects.create(owner=owner, festival=festival)
    application.template.is_active = False
    application.template.save(update_fields=["is_active"])
    data = {f"field_{question.pk}": "Участник"}
    _, form = save_application(actor=owner, application_id=application.pk, data=data)
    assert form.is_valid()
    with pytest.raises(PermissionDenied, match="Шаблон скрыт"):
        save_application(
            actor=owner, application_id=application.pk, data=data, submit=True
        )
    application.refresh_from_db()
    assert application.status == Application.Status.DRAFT
    client.force_login(owner)
    url = reverse("applications:new")
    assert "Копировать анкету" not in client.get(url).text


def test_festival_block_counts_the_chosen_template(cabinet):
    owner, _, festival, question, _, _ = cabinet
    event = festival.application_templates.create(name="Заявка мероприятия")
    for template in (question.template, event, event):
        Application.objects.create(
            owner=owner,
            festival=festival,
            status=Application.Status.ACTIVE,
            template=template,
        )
    block = PageBlock(
        kind=PageBlock.Kind.FESTIVAL, festival=festival, count_template=event
    )
    assert prepare_blocks([block], owner)[0].application_count == 2
    block.count_template = question.template
    assert prepare_blocks([block], owner)[0].application_count == 1


def test_registry_and_exports_only_include_selected_template(
    client, cabinet, admin_user
):
    owner, _, festival, participant, _, _ = cabinet
    event = festival.application_templates.create(name="Мероприятие")
    title = FormField.objects.create(
        festival=festival,
        template=event,
        field_type="text",
        label="Название мероприятия",
        in_application_name=True,
    )
    for question, answer in ((participant, "Участник"), (title, "Мастерская")):
        app = Application.objects.create(
            owner=owner, festival=festival, template=question.template, status="active"
        )
        ApplicationAnswer.objects.create(application=app, field=question, value=answer)

    client.force_login(admin_user)
    registry = reverse("admin:applications_application_changelist")
    registry_params = {
        "festival__id__exact": festival.pk,
        "application_template": event.pk,
    }
    answers = reverse("admin:applications_application_answers")
    answers_params = {"festival": festival.pk, "template": event.pk}
    assert list(client.get(registry, registry_params).context["cl"].queryset) == [app]
    assert [
        row["application"]
        for row in client.get(answers, answers_params).context["page_obj"]
    ] == [app]
    for url, params in ((registry, registry_params), (answers, answers_params)):
        response = client.get(url, {**params, "export": "all"})
        assert response.status_code == 200
        sheet = load_workbook(BytesIO(response.content)).active
        assert sheet.max_row == 2
        assert "Мастерская" in [cell.value for cell in sheet[2]]


@pytest.mark.parametrize(
    ("kind", "invalid", "display", "stored"),
    [
        ("datetime", "31.02.2030 18:45", "28.02.2030 18:45", "2030-02-28T18:45:00"),
        ("day", "31.02.2030", "28.02.2030", "2030-02-28"),
        ("time", "25:45", "18:45", "18:45:00"),
    ],
)
def test_calendar_answer_round_trip_without_finance(
    client, cabinet, kind, invalid, display, stored
):
    owner, _, festival, _, _, _ = cabinet
    template = festival.application_templates.create(name="Мероприятие")
    question = FormField.objects.create(
        festival=festival, template=template, field_type=kind, label="Начало"
    )
    client.force_login(owner)
    url = reverse("applications:new")
    opened = client.get(url, {"festival": festival.pk, "template": template.pk})
    assert "Предварительная стоимость" not in opened.text
    field_html = str(opened.context["form"][f"field_{question.pk}"])
    input_type = {"day": "date", "time": "time", "datetime": "datetime-local"}[kind]
    assert f'type="{input_type}"' in field_html
    assert " required" not in field_html
    payload = {
        "festival": festival.pk,
        "template": template.pk,
        "schema_revision": opened.context["schema_revision"],
        "form_snapshot": opened.context["form_snapshot"],
        "action": "submit",
        f"field_{question.pk}": invalid,
    }
    assert client.post(url, payload).context["form"].errors
    payload[f"field_{question.pk}"] = display
    assert client.post(url, payload).status_code == 302
    application = Application.objects.get()
    assert application.answers.get().value == stored
    edited = client.get(reverse("applications:edit", args=[application.pk]))
    edit_field = str(edited.context["form"][f"field_{question.pk}"])
    expected_value = {"datetime": stored[:16], "time": stored[:5], "day": stored}[kind]
    assert f'value="{expected_value}"' in edit_field
    detail = client.get(reverse("applications:detail", args=[application.pk]))
    assert display in detail.text
    assert "Стоимость и оплата" not in detail.text


def test_hide_template_keeps_draft_editable_and_recovers_open_new_form(
    cabinet, client, admin_user
):
    owner, _, festival, question, service, _ = cabinet
    draft = Application.objects.create(owner=owner, festival=festival)
    new_url = reverse("applications:new")
    edit_url = reverse("applications:edit", args=[draft.pk])
    client.force_login(owner)
    opened = client.get(new_url, {"festival": festival.pk})
    rows = template_editor_data(festival)
    revision = template_catalog_revision(festival)
    template = rows[0]
    template["is_active"] = False
    template["confirmed"] = template["hiding"]["token"]
    old_schema = template["schema"]
    template["schema"] = []
    with pytest.raises(ValidationError, match="активный вопрос"):
        prepare_templates(festival, rows, revision, admin_user)
    template["schema"] = old_schema
    prepared, _ = prepare_templates(festival, rows, revision, admin_user)
    write_templates(festival, prepared, admin_user)
    response = client.post(
        new_url,
        {
            "festival": festival.pk,
            "template": question.template_id,
            "schema_revision": opened.context["schema_revision"],
            "form_snapshot": opened.context["form_snapshot"],
            "action": "draft",
            f"field_{question.pk}": "Ответ из открытой вкладки",
        },
    )
    assert response.status_code == 409
    assert "Ответ из открытой вкладки" in response.context["recovery_text"]
    assert f'href="{new_url}?festival={festival.pk}"' in response.text
    current = client.get(edit_url)
    assert current.status_code == 200
    assert current.context["can_submit_draft"] is False
    saved = client.post(
        edit_url,
        {
            "festival": festival.pk,
            "template": question.template_id,
            "schema_revision": current.context["schema_revision"],
            "form_snapshot": current.context["form_snapshot"],
            "action": "draft",
            f"field_{question.pk}": "Исправленный ответ",
        },
    )
    assert saved.status_code == 302
    assert draft.answers.get(field=question).value == "Исправленный ответ"
