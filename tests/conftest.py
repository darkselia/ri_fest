from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations import RunPython


def pytest_collection_modifyitems(items):
    if connection.vendor != "postgresql":
        requires_postgres = pytest.mark.skip(reason="Requires isolated PostgreSQL")
        for item in items:
            if item.get_closest_marker("postgres"):
                item.add_marker(requires_postgres)


@pytest.fixture(autouse=True)
def allow_unrelated_vk_rollback(request, monkeypatch):
    historical_tests = {
        ("applications", "test_date_fee_migration.py"),
        ("applications", "test_service_migration.py"),
        ("billing", "test_financial_migration.py"),
        ("festivals", "test_migrations.py"),
        ("festivals", "test_team_migration.py"),
    }
    if (request.path.parent.name, request.path.name) not in historical_tests:
        return
    for module in (
        "accounts.migrations.0009_remove_vk_notification_switch",
        "notifications.migrations.0009_vk_subscriptions_control_delivery",
    ):
        for operation in import_module(module).Migration.operations:
            if isinstance(operation, RunPython) and not operation.reversible:
                monkeypatch.setattr(operation, "reverse_code", RunPython.noop)


@pytest.fixture(autouse=True)
def restore_postgres_organizer_teams(request):
    if not request.node.get_closest_marker("postgres"):
        return
    request.getfixturevalue("transactional_db")
    from django.contrib.auth.models import Group

    from accounts.admin import organizer_permissions
    from festivals.models import OrganizerTeam

    for name, flags in (
        ("Организаторы РИ-фест", {"is_site": True}),
        ("Тестовая", {"is_test": True}),
    ):
        group, _ = Group.objects.get_or_create(name=name)
        team, _ = OrganizerTeam.objects.get_or_create(group=group, defaults=flags)
        group.permissions.set(organizer_permissions(team))


@pytest.fixture(autouse=True)
def allow_historical_test_setup(request, monkeypatch):
    historical_tests = {
        ("applications", "test_date_fee_migration.py"),
        ("applications", "test_service_migration.py"),
        ("billing", "test_financial_migration.py"),
        ("festivals", "test_migrations.py"),
    }
    if (request.path.parent.name, request.path.name) not in historical_tests:
        return
    # Only the isolated historical tests bypass unrelated lossy text reversals.
    for module in (
        "applications.migrations.0018_info_rich_text",
        "content.migrations.0005_convert_markdown_to_html",
    ):
        operation = import_module(module).Migration.operations[0]
        monkeypatch.setattr(operation, "reverse_code", RunPython.noop)

    # Historical migrations recreate the old group when replayed in this test DB.
    operation = import_module(
        "festivals.migrations.0008_organizer_teams"
    ).Migration.operations[-1]
    original = operation.code

    def restore_test_groups(apps, schema_editor):
        Group = apps.get_model("auth", "Group")
        User = apps.get_model("accounts", "User")
        alias = schema_editor.connection.alias
        old = Group.objects.using(alias).filter(name="Организаторы").first()
        current = Group.objects.using(alias).filter(name="Организаторы РИ-фест").first()
        if old and current:
            current.permissions.add(*old.permissions.using(alias).all())
            for user in User.objects.using(alias).filter(groups=old):
                user.groups.add(current)
            old.delete(using=alias)
        original(apps, schema_editor)

    monkeypatch.setattr(operation, "code", restore_test_groups)
