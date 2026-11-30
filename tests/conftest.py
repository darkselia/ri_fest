from importlib import import_module

import pytest
from django.db.migrations import RunPython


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
