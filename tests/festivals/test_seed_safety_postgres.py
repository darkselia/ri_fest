from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier, local
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections
from django.db.models.query import QuerySet

from content.models import ContentFile
from festivals.models import Festival, OrganizerTeam

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_parallel_initial_seed_creates_one_festival(tmp_path, settings):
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


def test_initial_seed_removes_file_when_database_save_fails(tmp_path, settings):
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
