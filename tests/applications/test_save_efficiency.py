from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from applications.models import (
    Application,
    ApplicationAnswer,
    ApplicationServiceSelection,
    FormField,
    ServiceOption,
)
from applications.services import save_application
from notifications.models import NotificationEvent

pytestmark = pytest.mark.django_db


def test_many_answers_preserve_hidden_data_and_emit_only_actual_changes(
    cabinet, monkeypatch
):
    owner, _, festival, first, _, _ = cabinet
    app = Application.objects.create(owner=owner, festival=festival, status="active")
    questions = [
        FormField(
            festival=festival,
            template=first.template,
            field_type="text",
            label=f"Вопрос {i}",
            order=i + 10,
        )
        for i in range(55)
    ]
    FormField.objects.bulk_create(questions)
    hidden = FormField.objects.create(
        festival=festival, field_type="text", label="Скрытый", is_active=False
    )
    hidden_service = FormField.objects.create(
        festival=festival, field_type="service", label="Скрытая услуга", is_active=False
    )
    hidden_option = ServiceOption.objects.create(
        field=hidden_service, label="Сохранено", price="100"
    )
    ApplicationAnswer.objects.bulk_create(
        [
            ApplicationAnswer(application=app, field=field, value="Было")
            for field in [first, *questions, hidden]
        ]
    )
    ApplicationServiceSelection.objects.create(application=app, option=hidden_option)
    data = {f"field_{field.pk}": "Новое" for field in [first, *questions]}
    original_updated_at = app.updated_at
    monkeypatch.setattr(
        "django.utils.timezone.now", lambda: original_updated_at + timedelta(seconds=1)
    )
    with CaptureQueriesContext(connection) as queries:
        saved, form = save_application(actor=owner, application_id=app.pk, data=data)
    assert form.is_valid()
    assert len(queries) < 45
    assert saved.updated_at > original_updated_at
    assert ApplicationAnswer.objects.get(application=app, field=hidden).value == "Было"
    assert ApplicationServiceSelection.objects.filter(
        application=app, option=hidden_option
    ).exists()
    event = NotificationEvent.objects.get(
        application=app, event_type=NotificationEvent.Type.UPDATED
    )
    assert {item["field_id"] for item in event.changes} == {
        field.pk for field in [first, *questions]
    }
    save_application(actor=owner, application_id=app.pk, data=data)
    assert (
        NotificationEvent.objects.filter(
            application=app, event_type=NotificationEvent.Type.UPDATED
        ).count()
        == 1
    )
