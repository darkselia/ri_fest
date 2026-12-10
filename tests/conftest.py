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
def restore_postgres_organizer_teams(request):
    if not request.node.get_closest_marker("postgres"):
        return
    request.getfixturevalue("transactional_db")
    from django.contrib.auth.models import Group, Permission

    from festivals.models import OrganizerTeam

    group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
    OrganizerTeam.objects.get_or_create(group=group, defaults={"is_site": True})
    group.permissions.add(
        *Permission.objects.filter(
            content_type__app_label__in=("festivals", "applications", "content")
        )
    )
    group, _ = Group.objects.get_or_create(name="Тестовая")
    OrganizerTeam.objects.get_or_create(group=group, defaults={"is_test": True})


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
