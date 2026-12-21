from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier, Event, local
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections, connection
from django.db.models.query import QuerySet
from django.test import Client
from django.urls import reverse

from content.models import ContentFile, SiteSettings
from festivals.models import Festival, OrganizerTeam
from tests.content.test_settings_revision import settings_payload

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_settings_saved_while_seed_waits_for_answer_cancel_seed(
    admin_user, settings, tmp_path, monkeypatch
):
    settings.MEDIA_ROOT = tmp_path
    SiteSettings.objects.get_or_create(pk=1)
    asked, edited = Event(), Event()
    client = Client()
    client.force_login(admin_user)

    def answer(_):
        assert not connection.in_atomic_block
        asked.set()
        assert edited.wait(timeout=20)
        return "перезаписать"

    monkeypatch.setattr("builtins.input", answer)

    def seed():
        close_old_connections()
        try:
            call_command("seed_festival_2027", apply=True, stdout=StringIO())
            return "created"
        except CommandError as error:
            return str(error)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(seed)
        try:
            assert asked.wait(timeout=20)
            data = settings_payload(client)
            data["name"] = "Сохранено в админке"
            response = client.post(
                reverse("admin:content_sitesettings_change", args=[1]), data
            )
            assert response.status_code == 302
        finally:
            edited.set()
        assert "изменились" in pending.result(timeout=30)
    assert SiteSettings.objects.get(pk=1).name == "Сохранено в админке"
    assert not Festival.objects.exists() and not ContentFile.objects.exists()
    assert not list(tmp_path.rglob("*"))


def test_admin_old_form_cannot_overwrite_seed_in_progress(
    admin_user, settings, tmp_path, monkeypatch
):
    from festivals.management.commands import seed_festival_2027

    settings.MEDIA_ROOT = tmp_path
    SiteSettings.objects.get_or_create(pk=1)
    client = Client()
    client.force_login(admin_user)
    data = settings_payload(client)
    data["name"] = "Не перезаписывать сид"
    locked, attempted, proceed = Event(), Event(), Event()
    original_schema = seed_festival_2027.add_schema
    original_first = QuerySet.first
    thread_state = local()

    def pause(festival):
        locked.set()
        assert proceed.wait(timeout=20)
        original_schema(festival)

    def track_admin_lock(query):
        if (
            query.model is SiteSettings
            and query.query.select_for_update
            and getattr(thread_state, "admin", False)
        ):
            attempted.set()
        return original_first(query)

    monkeypatch.setattr("builtins.input", lambda _: "перезаписать")
    monkeypatch.setattr(seed_festival_2027, "add_schema", pause)
    monkeypatch.setattr(QuerySet, "first", track_admin_lock)

    def seed():
        close_old_connections()
        try:
            call_command("seed_festival_2027", apply=True, stdout=StringIO())
        finally:
            close_old_connections()

    def edit():
        close_old_connections()
        thread_state.admin = True
        try:
            response = client.post(
                reverse("admin:content_sitesettings_change", args=[1]), data
            )
            return response.status_code, response.content.decode()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        seeding = pool.submit(seed)
        try:
            assert locked.wait(timeout=20)
            editing = pool.submit(edit)
            assert attempted.wait(timeout=20)
        finally:
            proceed.set()
        seeding.result(timeout=30)
        status, html = editing.result(timeout=30)
    assert status == 200 and "Настройки сайта или ссылки изменились" in html
    assert SiteSettings.objects.get(pk=1).name == "РИ-фест"
    assert SiteSettings.objects.get(pk=1).logo_id
    assert Festival.objects.count() == 1


def test_parallel_initial_seed_creates_one_festival(tmp_path, settings, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "перезаписать")
    settings.MEDIA_ROOT = tmp_path
    team = OrganizerTeam.objects.get(is_site=True)
    barrier = Barrier(2)
    thread_state = local()
    original = QuerySet.exists

    def synchronize_preflight(query):
        result = original(query)
        if query.model is Festival and not getattr(thread_state, "checked", False):
            thread_state.checked = True
            barrier.wait(timeout=20)
        return result

    def run():
        try:
            call_command("seed_festival_2027", apply=True, stdout=StringIO())
            return "created"
        except CommandError:
            return "rejected"
        finally:
            close_old_connections()

    with patch.object(QuerySet, "exists", synchronize_preflight):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: run(), range(2)))
    assert sorted(results) == ["created", "rejected"]
    assert Festival.objects.filter(team=team).count() == 1


def test_initial_seed_removes_file_when_database_save_fails(
    tmp_path, settings, monkeypatch
):
    monkeypatch.setattr("builtins.input", lambda _: "перезаписать")
    settings.MEDIA_ROOT = tmp_path
    team = OrganizerTeam.objects.get(is_site=True)
    with patch.object(
        ContentFile, "save", side_effect=RuntimeError("synthetic failure")
    ):
        with pytest.raises(RuntimeError, match="synthetic failure"):
            call_command("seed_festival_2027", apply=True, stdout=StringIO())
    assert not Festival.objects.filter(team=team).exists()
    assert not ContentFile.objects.exists()
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]


def test_parallel_refresh_serializes_and_keeps_single_set(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    team = OrganizerTeam.objects.get(is_test=True)
    barrier = Barrier(2)

    def run():
        try:
            barrier.wait(timeout=20)
            call_command(
                "seed_demo_data", mode="refresh", apply=True, stdout=StringIO()
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: run(), range(2)))
    assert Festival.objects.filter(team=team, is_demo_seed=True).count() == 5


def test_refresh_rolls_back_delete_on_error(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    team = OrganizerTeam.objects.get(is_test=True)
    original = Festival.objects.create(
        team=team, is_demo_seed=True, name="Демо до ошибки"
    )
    with patch(
        "festivals.management.commands.seed_demo_data.User.objects.get_or_create",
        side_effect=RuntimeError("synthetic failure"),
    ):
        with pytest.raises(RuntimeError, match="synthetic failure"):
            call_command(
                "seed_demo_data", mode="refresh", apply=True, stdout=StringIO()
            )
    assert Festival.objects.filter(pk=original.pk, name="Демо до ошибки").exists()


def test_reset_preview_and_apply_only_target_test_team(settings):
    settings.DEBUG = True
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    team = OrganizerTeam.objects.get(is_test=True)
    site = OrganizerTeam.objects.get(is_site=True)
    manual = Festival.objects.create(team=team, name="Ручной тестовый фестиваль")
    actual = Festival.objects.create(team=site, name="Реальный фестиваль")
    output = StringIO()
    call_command("reset_festival_demo", stdout=output)
    assert Festival.objects.filter(pk=manual.pk).exists()
    assert "Найдено фестивалей: 1" in output.getvalue()
    call_command("reset_festival_demo", apply=True, stdout=StringIO())
    assert not Festival.objects.filter(pk=manual.pk).exists()
    assert Festival.objects.filter(pk=actual.pk).exists()
    settings.DEBUG = False
    with pytest.raises(CommandError, match="DEBUG=True"):
        call_command("reset_festival_demo", apply=True, stdout=StringIO())
