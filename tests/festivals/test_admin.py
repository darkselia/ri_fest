import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest
from django.contrib.admin.templatetags.admin_list import result_headers
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import override

from applications.models import FormField
from festivals.models import Festival, OrganizerTeam
from festivals.services import (
    festival_action_preview,
    metadata_revision,
    publish_festival,
    sync_festival_states,
    unpublish_festival,
)

pytestmark = pytest.mark.django_db


def test_russian_date_and_datetime_formats():
    with override("ru"):
        assert date_format(date(2030, 1, 28), "DATE_FORMAT") == "28.01.2030"
        assert (
            date_format(datetime(2030, 1, 28, 9, 5), "DATETIME_FORMAT")
            == "28.01.2030 09:05"
        )


def test_admin_create_and_errors(client, organizer, now):
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_add")
    response = client.get(url)
    assert response.status_code == 200
    assert response.context["adminform"].form["timezone"].value() == "Asia/Krasnoyarsk"
    assert "Актуальный статус" not in response.content.decode()
    assert "Сохранённый статус" not in response.content.decode()
    assert '<select name="timezone"' in response.content.decode()
    assert "UTC+07:00 — Красноярск" in response.content.decode()
    html = response.content.decode()
    assert "Сохранить черновик" in html
    assert "Сохранить и опубликовать" in html
    assert html.index('name="_publish"') < html.index('name="_save"')
    assert 'name="_continue"' not in html
    assert 'name="_addanother"' not in html
    response = client.post(
        url,
        {
            "name": "Синтетический",
            "timezone": "invalid",
        },
    )
    assert response.status_code == 200
    assert response.context["adminform"].form["name"].value() == "Синтетический"
    assert not Festival.objects.exists()
    response = client.post(
        url,
        {
            "name": "Черновик",
            "_save": "1",
            "timezone": "Asia/Krasnoyarsk",
            "status": "open",
            "published_at": "2030-01-01",
        },
    )
    assert response.status_code == 302
    festival = Festival.objects.get()
    assert festival.status == "draft"
    assert festival.published_at is None


def test_admin_publish_search_filter_and_no_delete(client, organizer, draft, now):
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_changelist")
    change_url = reverse("admin:festivals_festival_change", args=[draft.pk])
    response = client.get(change_url)
    assert 'name="_publish"' in response.content.decode()
    html = response.content.decode()
    assert "Управление фестивалем" not in html
    assert html.index('name="name"') < html.index('name="_save"')
    assert html.index('name="_publish"') < html.index('name="_save"')
    assert 'form="festival_form" name="_save"' in html
    assert 'form="festival_form" name="_publish"' in html
    response = client.post(
        change_url,
        {
            "name": "Новое название",
            "metadata_revision": response.context["adminform"]
            .form["metadata_revision"]
            .value(),
            "start_date": "2030-01-28",
            "end_date": "2030-01-31",
            "timezone": "Asia/Krasnoyarsk",
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    draft.refresh_from_db()
    assert draft.status == "open"
    assert draft.name == "Новое название"
    assert 'name="_publish"' not in client.get(change_url).content.decode()
    response = client.get(
        url, {"q": "Новое название", "status__exact": "open", "o": "2"}
    )
    assert response.status_code == 200
    assert list(response.context["cl"].queryset) == [draft]
    assert 'name="action"' not in response.content.decode()
    assert 'name="_selected_action"' not in response.content.decode()
    assert "Актуальный статус" not in response.content.decode()
    assert (
        client.post(
            reverse("admin:festivals_festival_delete", args=[draft.pk])
        ).status_code
        == 403
    )


@pytest.mark.parametrize("superuser", [False, True])
def test_archive_direct_post_denied_and_return_to_draft_confirmed(
    client, organizer, django_user_model, draft, now, superuser
):
    actor = organizer
    if superuser:
        actor = django_user_model.objects.create_superuser("root@example.invalid")
    publish_festival(draft.pk, actor=actor)
    sync_festival_states(at=datetime(2031, 1, 1, tzinfo=timezone.utc))
    client.force_login(actor)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    response = client.get(url)
    assert response.status_code == 200
    assert 'name="_publish"' not in response.text
    assert client.post(url, {"name": "Hack", "timezone": "UTC"}).status_code == 403
    return_url = reverse("admin:festivals_festival_unpublish", args=[draft.pk])
    assert f'href="{return_url}"' in response.text
    preview = client.get(return_url)
    assert preview.status_code == 200
    draft.refresh_from_db()
    assert draft.status == "archived"
    response = client.post(
        return_url, {"confirmation": preview.context["confirmation"]}
    )
    assert response.status_code == 302
    draft.refresh_from_db()
    assert draft.status == "draft"


@pytest.mark.parametrize("state", ["draft", "open", "running", "archived", "expired"])
@pytest.mark.parametrize("role", ["organizer", "superuser", "viewer"])
def test_return_links_are_in_history_toolbar_without_duplicates(
    client, organizer, django_user_model, draft, now, monkeypatch, state, role
):
    at = now
    if state != "draft":
        publish_festival(draft.pk, actor=organizer)
        if state == "running":
            at = datetime(2030, 1, 29, tzinfo=timezone.utc)
        elif state in {"archived", "expired"}:
            at = datetime(2030, 2, 1, tzinfo=timezone.utc)
        if state == "archived":
            sync_festival_states(at=at)
    monkeypatch.setattr("festivals.services.timezone.now", lambda: at)
    actor = organizer
    if role == "superuser":
        actor = django_user_model.objects.create_superuser("tools-root@example.invalid")
    elif role == "viewer":
        actor = django_user_model.objects.create_user(
            "tools-viewer@example.invalid", is_staff=True
        )
        team = OrganizerTeam.objects.create(group=Group.objects.create(name="Просмотр"))
        draft.team = team
        draft.save(update_fields=["team"])
        actor.groups.add(team.group)
        actor.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="festivals", codename="view_festival"
            )
        )
    client.force_login(actor)
    before = Festival.objects.values().get(pk=draft.pk)
    response = client.get(reverse("admin:festivals_festival_change", args=[draft.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    history = reverse("admin:festivals_festival_history", args=[draft.pk])
    assert html.count(f'href="{history}"') == 1

    for action, visible in [
        (
            "archive",
            role != "viewer" and state in {"open", "running"},
        ),
        ("unpublish", role != "viewer" and state != "draft"),
    ]:
        url = reverse(f"admin:festivals_festival_{action}", args=[draft.pk])
        assert html.count(f'href="{url}"') == int(visible)
    can_publish = state == "draft" and role != "viewer"
    assert "Управление фестивалем" not in html
    assert ('name="_publish"' in html) == can_publish
    assert ("Сохранить черновик" in html) == can_publish
    save_button = re.search(
        r'<button\b[^>]*name="_save"[^>]*>(.*?)</button>', html, re.S
    )
    assert bool(save_button and save_button.group(1).strip() == "Сохранить") == (
        role != "viewer" and state in {"open", "running"}
    )
    assert 'name="_continue"' not in html
    assert 'name="_addanother"' not in html
    assert Festival.objects.values().get(pk=draft.pk) == before


@pytest.mark.parametrize("superuser", [False, True])
@pytest.mark.parametrize("day", [1, 29])
def test_form_opened_before_archive_cannot_save_without_sync(
    client, organizer, django_user_model, draft, now, monkeypatch, superuser, day
):
    actor = organizer
    if superuser:
        actor = django_user_model.objects.create_superuser(
            "archive-root@example.invalid"
        )
    publish_festival(
        draft.pk, actor=actor, at=datetime(2030, 1, day, tzinfo=timezone.utc)
    )
    boundary = datetime(2030, 1, 31, 17, tzinfo=timezone.utc)
    opened_at = boundary - timedelta(microseconds=1)
    monkeypatch.setattr("festivals.services.timezone.now", lambda: opened_at)
    client.force_login(actor)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    response = client.get(url)
    assert response.status_code == 200
    assert response.context["has_change_permission"]
    before = Festival.objects.values().get(pk=draft.pk)

    monkeypatch.setattr("festivals.services.timezone.now", lambda: boundary)
    response = client.post(
        url,
        {
            "name": "Не должно сохраниться",
            "start_date": "2031-01-28",
            "end_date": "2031-01-31",
            "timezone": "Etc/GMT+12",
            "_save": "1",
        },
    )
    assert response.status_code == 403
    assert Festival.objects.values().get(pk=draft.pk) == before
    response = client.get(url)
    assert response.status_code == 200
    assert not response.context["has_change_permission"]
    assert not response.context["can_archive_festival"]
    assert response.context["can_unpublish_festival"]
    assert Festival.objects.values().get(pk=draft.pk) == before


def test_date_archival_requires_confirmation_and_preserves_pending_values(
    client, organizer, draft, now
):
    publish_festival(draft.pk, actor=organizer)
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    before = Festival.objects.values().get(pk=draft.pk)
    revision = client.get(url).context["adminform"].form["metadata_revision"].value()
    response = client.post(
        url,
        {
            "name": "Новое название",
            "metadata_revision": revision,
            "start_date": "2029-01-01",
            "end_date": "2029-01-02",
            "timezone": "UTC",
            "_save": "1",
        },
    )
    assert response.status_code == 200
    assert response.context["pending_save"]
    assert response.context["application_count"] == 0
    assert "Новое название" in response.text
    assert Festival.objects.values().get(pk=draft.pk) == before
    response = client.post(
        url,
        {
            "_confirm_festival_save": "1",
            "confirmation": response.context["confirmation"],
            "name": "Подменённое название",
        },
    )
    assert response.status_code == 302
    draft.refresh_from_db()
    assert draft.status == "archived"
    assert draft.name == "Новое название"
    assert draft.end_date == date(2029, 1, 2)


def test_archive_csrf_and_permission(client, organizer, draft, now, django_user_model):
    from django.test import Client

    url = reverse("admin:festivals_festival_archive", args=[draft.pk])
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(organizer)
    assert csrf_client.post(url, {}).status_code == 403
    staff = django_user_model.objects.create_user(
        "staff@example.invalid", is_staff=True
    )
    client.force_login(staff)
    assert client.get(url).status_code == 403


def test_group_has_expected_festival_permissions():
    group = Group.objects.get(name="Организаторы РИ-фест")
    assert set(
        group.permissions.filter(content_type__app_label="festivals").values_list(
            "codename", flat=True
        )
    ) == {
        "add_festival",
        "view_festival",
        "change_festival",
        "publish_festival",
        "restore_festival",
        "delete_festival",
    }


def test_removed_bulk_publication_does_nothing(client, organizer, draft, now):
    second = Festival.objects.create(
        name="Другой",
        team=draft.team,
        start_date=date(2030, 1, 28),
        end_date=date(2030, 1, 31),
    )
    client.force_login(organizer)
    response = client.post(
        reverse("admin:festivals_festival_changelist"),
        {
            "action": "publish_selected",
            "_selected_action": [draft.pk, second.pk],
        },
    )
    assert response.status_code == 200
    assert not Festival.objects.exclude(status="draft").exists()


def test_list_has_no_actions_and_sorts_by_requested_columns(
    client, organizer, draft, now
):
    client.force_login(organizer)
    later = Festival.objects.create(
        name="Альфа",
        team=draft.team,
        start_date=date(2030, 2, 1),
        end_date=date(2030, 2, 2),
    )
    list_url = reverse("admin:festivals_festival_changelist")
    response = client.get(list_url)
    assert "28.01.2030" in response.content.decode()
    assert "01.02.2030" in response.content.decode()
    headers = list(result_headers(response.context["cl"]))
    assert [str(header["text"]) for header in headers if header["sortable"]] == [
        "Название",
        "Статус",
        "Дата начала",
        "Дата окончания",
    ]
    assert [obj.pk for obj in response.context["cl"].queryset] == [draft.pk, later.pk]
    assert "Действия" not in [str(header["text"]) for header in headers]
    assert "formaction=" not in response.content.decode()
    assert "Актуальный статус" not in response.content.decode()
    response = client.get(list_url, {"o": "-2"})
    assert [obj.pk for obj in response.context["cl"].queryset] == [later.pk, draft.pk]


def test_return_to_draft_requires_csrf_and_permission(
    client, organizer, django_user_model, draft, now
):
    from django.test import Client

    publish_festival(draft.pk, actor=organizer)
    url = reverse("admin:festivals_festival_unpublish", args=[draft.pk])
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(organizer)
    assert csrf_client.post(url, {}).status_code == 403
    viewer = django_user_model.objects.create_user(
        "viewer@example.invalid", is_staff=True
    )
    team = OrganizerTeam.objects.create(group=Group.objects.create(name="Просмотр"))
    draft.team = team
    draft.save(update_fields=["team"])
    viewer.groups.add(team.group)
    viewer.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="festivals", codename="view_festival"
        )
    )
    client.force_login(viewer)
    response = client.get(reverse("admin:festivals_festival_change", args=[draft.pk]))
    assert response.status_code == 200
    assert f'href="{url}"' not in response.content.decode()
    assert client.get(url).status_code == 403
    assert client.post(url, {}).status_code == 403
    draft.refresh_from_db()
    assert draft.status == "open"


@pytest.mark.parametrize(
    "at,stored_archive",
    [
        (datetime(2030, 1, 1, tzinfo=timezone.utc), False),
        (datetime(2030, 1, 29, tzinfo=timezone.utc), False),
        (datetime(2030, 2, 1, tzinfo=timezone.utc), True),
        (datetime(2030, 2, 1, tzinfo=timezone.utc), False),
    ],
)
def test_return_to_draft_from_every_state_is_confirmed(
    client, organizer, draft, now, monkeypatch, at, stored_archive
):
    published = publish_festival(draft.pk, actor=organizer)
    if stored_archive:
        sync_festival_states(at=at)
    monkeypatch.setattr("festivals.services.timezone.now", lambda: at)
    client.force_login(organizer)
    change_url = reverse("admin:festivals_festival_change", args=[draft.pk])
    url = reverse("admin:festivals_festival_unpublish", args=[draft.pk])
    response = client.get(change_url)
    assert f'href="{url}"' in response.content.decode()
    draft.refresh_from_db()
    original_status = draft.status
    response = client.get(url)
    assert response.status_code == 200
    assert "Вернуть фестиваль в черновик" in response.content.decode()
    draft.refresh_from_db()
    assert draft.status == original_status
    response = client.post(url, {"confirmation": response.context["confirmation"]})
    assert response.status_code == 302
    assert response.url == change_url
    draft.refresh_from_db()
    assert draft.status == "draft"
    assert draft.published_at == published.published_at
    assert draft.start_date == published.start_date
    assert draft.end_date == published.end_date
    assert draft.timezone == published.timezone
    assert sync_festival_states(at=at) == 0
    assert 'name="_publish"' in client.get(change_url).content.decode()


@pytest.mark.parametrize("create", [False, True])
def test_publish_invalid_form_keeps_values(client, organizer, draft, now, create):
    client.force_login(organizer)
    url = (
        reverse("admin:festivals_festival_add")
        if create
        else reverse("admin:festivals_festival_change", args=[draft.pk])
    )
    response = client.post(
        url,
        {
            "name": "Исправленное название",
            "metadata_revision": metadata_revision(draft),
            "start_date": "2030-02-10",
            "end_date": "2030-01-01",
            "timezone": "UTC",
            "_publish": "1",
        },
    )
    assert response.status_code == 200
    form = response.context["adminform"].form
    assert form.errors
    assert form["name"].value() == "Исправленное название"
    draft.refresh_from_db()
    assert draft.status == "draft"
    assert draft.name == "Синтетический фестиваль"
    assert Festival.objects.count() == 1


@pytest.mark.parametrize("conflict", [False, True])
def test_publish_business_error_keeps_draft(client, organizer, draft, now, conflict):
    if conflict:
        other = Festival.objects.create(
            name="Другой",
            team=draft.team,
            start_date=draft.start_date,
            end_date=draft.end_date,
        )
        FormField.objects.create(festival=other, label="Имя", field_type="text")
        publish_festival(other.pk, actor=organizer)
    client.force_login(organizer)
    response = client.post(
        reverse("admin:festivals_festival_change", args=[draft.pk]),
        {
            "name": draft.name,
            "metadata_revision": metadata_revision(draft),
            "start_date": "2030-01-28" if conflict else "",
            "end_date": "2030-01-31" if conflict else "",
            "timezone": "UTC",
            "_publish": "1",
        },
        follow=True,
    )
    assert response.status_code == 200
    draft.refresh_from_db()
    if conflict:
        assert draft.status == "open"
        assert draft.published_at is not None
        assert not any(message.level == 40 for message in response.context["messages"])
    else:
        assert any(message.level == 40 for message in response.context["messages"])
        assert draft.status == "draft"
        assert draft.published_at is None


@pytest.mark.parametrize("create", [False, True])
def test_publish_csrf_and_permission(
    client, django_user_model, organizer, draft, now, create
):
    from django.test import Client

    url = (
        reverse("admin:festivals_festival_add")
        if create
        else reverse("admin:festivals_festival_change", args=[draft.pk])
    )
    data = {
        "name": "Не должно сохраниться",
        "metadata_revision": metadata_revision(draft),
        "start_date": "2030-01-28",
        "end_date": "2030-01-31",
        "timezone": "UTC",
        "_publish": "1",
    }
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(organizer)
    assert csrf_client.post(url, data).status_code == 403
    staff = django_user_model.objects.create_user(
        "editor@example.invalid", is_staff=True
    )
    staff.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="festivals", codename="add_festival"
        ),
        Permission.objects.get(
            content_type__app_label="festivals", codename="change_festival"
        ),
    )
    staff.groups.add(draft.team.group)
    draft.team.group.permissions.remove(
        Permission.objects.get(
            content_type__app_label="festivals", codename="publish_festival"
        )
    )
    client.force_login(staff)
    assert 'name="_publish"' not in client.get(url).content.decode()
    assert client.post(url, data).status_code == 403
    draft.refresh_from_db()
    assert draft.status == "draft"
    assert draft.name == "Синтетический фестиваль"
    assert Festival.objects.count() == 1


@pytest.mark.parametrize("day", [1, 29])
def test_first_save_requires_question_setup_before_publication(
    client, organizer, now, monkeypatch, day
):
    at = datetime(2030, 1, day, tzinfo=timezone.utc)
    monkeypatch.setattr("festivals.services.timezone.now", lambda: at)
    client.force_login(organizer)
    response = client.post(
        reverse("admin:festivals_festival_add"),
        {
            "name": "Публикация при создании",
            "start_date": "2030-01-28",
            "end_date": "2030-01-31",
            "timezone": "Asia/Krasnoyarsk",
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    festival = Festival.objects.get()
    assert festival.status == "draft"
    assert festival.name == "Публикация при создании"
    assert festival.start_date == date(2030, 1, 28)
    assert festival.end_date == date(2030, 1, 31)
    assert festival.timezone == "Asia/Krasnoyarsk"
    assert festival.published_at is None
    assert response.url == reverse(
        "admin:festivals_festival_change", args=[festival.pk]
    )
    assert "Сохранить черновик" in client.get(response.url).content.decode()


@pytest.mark.parametrize("reason", ["missing_dates", "past", "missing_schema"])
def test_failed_first_publication_saves_one_draft(client, organizer, now, reason):
    data = {
        "name": "Черновик после ошибки публикации",
        "start_date": "2030-01-28",
        "end_date": "2030-01-31",
        "timezone": "Asia/Krasnoyarsk",
        "_publish": "1",
    }
    if reason == "missing_dates":
        data.update(start_date="", end_date="")
    elif reason == "past":
        data.update(start_date="2029-01-28", end_date="2029-01-31")
    client.force_login(organizer)
    response = client.post(reverse("admin:festivals_festival_add"), data, follow=True)
    assert response.status_code == 200
    assert any(
        message.level == 40 and "Черновик сохранён" in str(message)
        for message in response.context["messages"]
    )
    festival = Festival.objects.get(name=data["name"])
    change_url = reverse("admin:festivals_festival_change", args=[festival.pk])
    assert response.redirect_chain == [(change_url, 302)]
    assert festival.status == "draft"
    assert festival.published_at is None
    assert festival.name == data["name"]
    assert response.context["adminform"].form["name"].value() == data["name"]
    count = Festival.objects.count()

    # Retry from the redirected card, rather than creating another festival.
    FormField.objects.create(festival=festival, label="Имя", field_type="text")
    data.update(start_date="2030-01-28", end_date="2030-01-31")
    data["metadata_revision"] = (
        response.context["adminform"].form["metadata_revision"].value()
    )
    response = client.post(change_url, data)
    assert response.status_code == 302
    assert Festival.objects.count() == count
    festival.refresh_from_db()
    assert festival.status == "open"


def test_save_draft_and_republish_keep_first_publication(client, organizer, draft, now):
    published = publish_festival(draft.pk, actor=organizer)
    preview = festival_action_preview(draft.pk, actor=organizer, action="unpublish")
    unpublish_festival(draft.pk, actor=organizer, confirmation=preview["confirmation"])
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    data = {
        "name": "Сохранённый черновик",
        "metadata_revision": client.get(url)
        .context["adminform"]
        .form["metadata_revision"]
        .value(),
        "start_date": "2030-01-28",
        "end_date": "2030-01-31",
        "timezone": "Asia/Krasnoyarsk",
        "_save": "1",
    }
    assert client.post(url, data).status_code == 302
    draft.refresh_from_db()
    assert draft.status == "draft"
    assert draft.name == data["name"]
    assert draft.published_at == published.published_at
    data.pop("_save")
    data["_publish"] = "1"
    data["metadata_revision"] = (
        client.get(url).context["adminform"].form["metadata_revision"].value()
    )
    assert client.post(url, data).status_code == 302
    draft.refresh_from_db()
    assert draft.status == "open"
    assert draft.published_at == published.published_at


def test_festival_submit_buttons_do_not_replace_user_admin(client, django_user_model):
    actor = django_user_model.objects.create_superuser("users-admin@example.invalid")
    client.force_login(actor)
    response = client.get(reverse("admin:accounts_user_add"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Сохранить черновик" not in html
    assert 'name="_publish"' not in html
    assert 'name="_continue"' in html
    assert 'name="_addanother"' in html


def test_timezone_negative_offset_selection(client, organizer, now):
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_add")
    response = client.get(url)
    choices = dict(response.context["adminform"].form.fields["timezone"].choices)
    assert len(choices) == 27
    assert choices["Etc/GMT+12"] == "UTC-12:00"
    assert choices["Etc/GMT-14"] == "UTC+14:00"
    assert choices["UTC"] == "UTC+00:00"
    assert choices["Etc/GMT+5"] == "UTC-05:00"
    assert choices["Etc/GMT-3"] == "UTC+03:00"
    assert [label for label in choices.values() if " — " in label] == [
        "UTC+07:00 — Красноярск"
    ]
    response = client.post(url, {"name": "Западный пояс", "timezone": "Etc/GMT+5"})
    assert response.status_code == 302
    assert Festival.objects.get().timezone == "Etc/GMT+5"


@pytest.mark.parametrize(
    "zone,label",
    [
        ("Asia/Kathmandu", "UTC+05:45"),
        ("Europe/Moscow", "UTC+03:00"),
        ("America/New_York", "UTC-05:00"),
    ],
)
def test_existing_timezone_is_preserved(client, organizer, draft, now, zone, label):
    draft.timezone = zone
    draft.save(update_fields=["timezone"])
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    response = client.get(url)
    form = response.context["adminform"].form
    assert form["timezone"].value() == zone
    assert dict(form.fields["timezone"].choices)[zone] == label
    response = client.post(
        url,
        {
            "name": draft.name,
            "timezone": zone,
            "metadata_revision": form["metadata_revision"].value(),
            "start_date": "2030-01-28",
            "end_date": "2030-01-31",
        },
    )
    assert response.status_code == 302
    draft.refresh_from_db()
    assert draft.timezone == zone


@pytest.mark.parametrize(
    "direction,description",
    [
        ("ahead", "опережает его"),
        ("behind", "отстаёт от него"),
    ],
)
def test_admin_timezone_hint_is_russian(client, organizer, direction, description):
    client.force_login(organizer)
    response = client.get(reverse("admin:jsi18n"))
    assert response.status_code == 200
    catalog = json.loads(
        re.search(
            r"const newcatalog = (\{.*?\});",
            response.content.decode(),
            re.S,
        ).group(1)
    )
    key = (
        "Note: Enter times in the %(timezone)s timezone. "
        f"(You are %(offset)s hour {direction}.)"
    )
    for form, suffix in zip(
        catalog[key], ("час", "часа", "часов", "часа"), strict=True
    ):
        rendered = form % {"timezone": "UTC", "offset": 7}
        assert rendered.startswith("Примечание: вводите время")
        assert description in rendered
        assert rendered.endswith(f"7 {suffix}.")


def test_admin_javascript_catalog_requires_staff(client):
    assert client.get(reverse("admin:jsi18n")).status_code == 302


@pytest.mark.parametrize("action", ["unpublish", "archive", "delete_permanently"])
def test_action_confirmation_refreshes_after_new_application(
    client, organizer, draft, now, django_user_model, action
):
    from applications.models import Application

    publish_festival(draft.pk, actor=organizer)
    client.force_login(organizer)
    url = reverse(f"admin:festivals_festival_{action}", args=[draft.pk])
    preview = client.get(url)
    assert preview.context["application_count"] == 0
    owner = django_user_model.objects.create_user("preview-owner@example.invalid")
    record = Application.objects.create(owner=owner, festival=draft, status="active")
    response = client.post(url, {"confirmation": preview.context["confirmation"]})
    assert response.status_code == 409
    assert response.context["application_count"] == 1
    assert Festival.objects.get(pk=draft.pk).status == "open"
    record.refresh_from_db()
    assert record.status == "active"
    response = client.post(url, {"confirmation": response.context["confirmation"]})
    assert response.status_code == 302
    if action == "delete_permanently":
        assert not Festival.objects.filter(pk=draft.pk).exists()
        assert not Application.objects.filter(pk=record.pk).exists()
        assert django_user_model.objects.filter(pk=owner.pk).exists()
    else:
        record.refresh_from_db()
        assert record.status == ("archived" if action == "archive" else "draft")


@pytest.mark.parametrize("suffix", ["restore", "soft-delete", "restore-deleted"])
def test_removed_action_urls_cannot_mutate(client, organizer, draft, now, suffix):
    publish_festival(draft.pk, actor=organizer)
    client.force_login(organizer)
    before = Festival.objects.values().get(pk=draft.pk)
    response = client.post(f"/admin/festivals/festival/{draft.pk}/{suffix}/", {})
    assert response.status_code in (302, 404)
    assert Festival.objects.values().get(pk=draft.pk) == before


def test_pending_date_confirmation_rejects_tampering(client, organizer, draft, now):
    publish_festival(draft.pk, actor=organizer)
    client.force_login(organizer)
    url = reverse("admin:festivals_festival_change", args=[draft.pk])
    before = Festival.objects.values().get(pk=draft.pk)
    response = client.post(
        url, {"_confirm_festival_save": "1", "confirmation": "forged"}
    )
    assert response.status_code == 409
    assert Festival.objects.values().get(pk=draft.pk) == before


def test_direct_archive_post_of_draft_is_rejected(client, organizer, draft, now):
    client.force_login(organizer)
    before = Festival.objects.values().get(pk=draft.pk)
    response = client.post(
        reverse("admin:festivals_festival_archive", args=[draft.pk]),
        {"confirmation": "invalid"},
    )
    assert response.status_code == 400
    assert Festival.objects.values().get(pk=draft.pk) == before


def test_pending_date_confirmation_requires_csrf(organizer, draft, now):
    from django.test import Client

    secure = Client(enforce_csrf_checks=True)
    secure.force_login(organizer)
    response = secure.post(
        reverse("admin:festivals_festival_change", args=[draft.pk]),
        {"_confirm_festival_save": "1", "confirmation": "invalid"},
    )
    assert response.status_code == 403
