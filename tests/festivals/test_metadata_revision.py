import json
from datetime import date

import pytest
from django.urls import reverse

from applications.schema import export_schema, schema_revision
from festivals.models import Festival
from festivals.services import (
    FestivalActionConflict,
    festival_action_preview,
    metadata_revision,
    publish_festival,
    save_festival,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("published", [False, True])
@pytest.mark.parametrize("action", ["_save", "_publish"])
def test_old_tab_cannot_overwrite_metadata(
    client, organizer, draft, now, published, action
):
    if published:
        publish_festival(draft.pk, actor=organizer)
        draft.refresh_from_db()
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    form = client.get(url).context["adminform"].form
    data = {
        "name": draft.name,
        "start_date": draft.start_date.isoformat(),
        "end_date": draft.end_date.isoformat(),
        "timezone": draft.timezone,
        "schema_revision": schema_revision(draft),
        "schema": json.dumps(export_schema(draft)),
        "_save": "1",
    }
    data["metadata_revision"] = form["metadata_revision"].value()
    assert client.post(url, {**data, "name": "Новое название"}).status_code == 302
    response = client.post(url, {**data, action: "1", "timezone": "UTC"})
    draft.refresh_from_db()
    assert draft.name == "Новое название"
    assert draft.timezone == data["timezone"]
    assert response.status_code == 200
    assert response.context["adminform"].form.errors
    assert response.context["adminform"].form["timezone"].value() == "UTC"
    assert (
        response.context["adminform"].form["metadata_revision"].value()
        == data["metadata_revision"]
    )


@pytest.mark.parametrize("revision", [None, "", "invalid"])
def test_missing_or_invalid_metadata_revision_does_not_save(
    client, organizer, draft, now, revision
):
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    data = {"name": "Подмена", "timezone": "UTC"}
    if revision is not None:
        data["metadata_revision"] = revision
    response = client.post(url, data)
    assert response.status_code == 200
    assert "Данные фестиваля изменились" in response.text
    draft.refresh_from_db()
    assert draft.name == "Синтетический фестиваль"


def test_metadata_conflict_prevents_schema_changes(client, organizer, draft, now):
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    form = client.get(url).context["adminform"].form
    rows = export_schema(draft)
    rows[0]["label"] = "Не записывать вопрос"
    save_festival(draft.pk, actor=organizer, changes={"name": "Новое название"})
    response = client.post(
        url,
        {
            "name": draft.name,
            "timezone": draft.timezone,
            "metadata_revision": form["metadata_revision"].value(),
            "schema_revision": form["schema_revision"].value(),
            "schema": json.dumps(rows),
        },
    )
    assert response.status_code == 200
    assert draft.form_fields.get().label == "Имя"


def test_metadata_revision_survives_validation_retry(client, organizer, draft, now):
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    revision = client.get(url).context["adminform"].form["metadata_revision"].value()
    data = {"name": "", "timezone": "UTC", "metadata_revision": revision}
    invalid = client.post(url, data)
    assert invalid.status_code == 200
    assert invalid.context["adminform"].form["metadata_revision"].value() == revision
    data["name"] = "Исправлено"
    assert client.post(url, data).status_code == 302
    draft.refresh_from_db()
    assert draft.name == "Исправлено" and draft.timezone == "UTC"


def test_stale_archiving_changes_cannot_be_confirmed(organizer, draft, now):
    publish_festival(draft.pk, actor=organizer)
    draft.refresh_from_db()
    changes = {
        "name": "Из старой формы",
        "start_date": date(2029, 1, 1),
        "end_date": date(2029, 1, 2),
        "_metadata_revision": metadata_revision(draft),
    }
    preview = festival_action_preview(
        draft.pk, actor=organizer, action="save", changes=changes
    )
    save_festival(draft.pk, actor=organizer, changes={"name": "Свежие данные"})
    with pytest.raises(FestivalActionConflict, match="Данные фестиваля изменились"):
        save_festival(
            draft.pk,
            actor=organizer,
            changes=changes,
            confirmation=preview["confirmation"],
        )
    with pytest.raises(FestivalActionConflict):
        festival_action_preview(
            draft.pk, actor=organizer, action="save", changes=changes
        )
    draft.refresh_from_db()
    assert draft.name == "Свежие данные" and draft.status == Festival.Status.OPEN
