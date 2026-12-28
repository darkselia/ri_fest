from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse

from applications.models import Application
from applications.services import save_application
from applications.views import (
    application_context,
    available_festivals,
    dashboard_context,
)
from billing.fee_locks import fee_lock_allowed
from billing.services import change_paid_amount, payment_allowed
from content.models import Page, PageBlock, PageVersion
from festivals.models import Festival, OrganizerTeam
from festivals.services import get_effective_status, sync_festival_states

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def ensure_site_team(db):
    if not OrganizerTeam.objects.filter(is_site=True).exists():
        group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
        OrganizerTeam.objects.get_or_create(group=group, defaults={"is_site": True})


@pytest.mark.parametrize("zone", ["Asia/Krasnoyarsk", "America/New_York"])
@pytest.mark.parametrize(
    "boundary,offset,expected",
    [
        ("start", -1, "open"),
        ("start", 0, "running"),
        ("end", -1, "running"),
        ("end", 0, "archived"),
    ],
)
@pytest.mark.parametrize("sync_first", [False, True])
def test_festival_status_is_consistent_at_calendar_boundaries(
    client,
    cabinet,
    django_user_model,
    monkeypatch,
    zone,
    boundary,
    offset,
    expected,
    sync_first,
):
    owner, _, festival, field, _, _ = cabinet
    festival.timezone = zone
    festival.save(update_fields=["timezone"])
    application = Application.objects.create(
        owner=owner, festival=festival, status="active"
    )
    page = Page.objects.create(slug="status-boundary", published_slug="status-boundary")
    version = PageVersion.objects.create(
        page=page, state="published", title="Фестиваль"
    )
    PageBlock.objects.create(
        version=version,
        position=0,
        kind="festival",
        festival=festival,
        count_template=field.template,
    )
    day = (
        festival.start_date
        if boundary == "start"
        else festival.end_date + timedelta(days=1)
    )
    at = datetime.combine(day, datetime.min.time(), tzinfo=ZoneInfo(zone)).astimezone(
        timezone.utc
    ) + timedelta(microseconds=offset)
    monkeypatch.setattr("django.utils.timezone.now", lambda: at)
    if sync_first:
        sync_festival_states(at=at)
    festival.refresh_from_db()
    application.refresh_from_db()
    application.festival = festival
    assert get_effective_status(festival) == expected
    assert festival.status == (expected if sync_first else "open")
    assert application.status == (
        "archived" if sync_first and expected == "archived" else "active"
    )

    assert (festival in available_festivals(owner)) == (expected == "open")
    card = application_context(application)
    assert card["can_edit"] == (expected == "open")
    assert card["archived"] == (expected == "archived")
    counts = dashboard_context(owner, {})["application_counts"]
    assert counts["submitted"] == (expected != "archived")
    assert counts["archive"] == (expected == "archived")
    html = client.get(reverse("content_page", args=[page.slug])).content.decode()
    assert ("Фестиваль завершён" in html) == (expected == "archived")
    if expected == "archived":
        archive_caption = "с 1 участником" if sync_first else "без участников"
        assert f"Фестиваль прошёл {archive_caption}" in html
    else:
        assert "Активных анкет: 1" in html
    assert payment_allowed(application)
    assert fee_lock_allowed(application) == (expected != "archived")

    with transaction.atomic():
        if expected == "open":
            _, form = save_application(
                actor=owner,
                festival_id=festival.pk,
                data={f"field_{field.pk}": "Тест"},
                submit=True,
            )
            assert form.is_valid()
        else:
            with pytest.raises(PermissionDenied, match="Приём анкет закрыт"):
                save_application(
                    actor=owner,
                    festival_id=festival.pk,
                    data={f"field_{field.pk}": "Тест"},
                    submit=True,
                )
        transaction.set_rollback(True)

    employee = django_user_model.objects.create_superuser(
        "status-admin@example.invalid"
    )
    result = change_paid_amount(
        festival_id=festival.pk,
        application_id=application.pk,
        actor=employee,
        action="add",
        amount="100.00",
        operation_id=uuid4(),
    )
    assert result.application.paid_amount == 100
    festival.refresh_from_db()
    application.refresh_from_db()
    assert festival.status == expected
    assert application.status == ("archived" if expected == "archived" else "active")


def test_saved_running_festival_with_future_calendar_is_available(cabinet):
    owner, _, festival, _, _, _ = cabinet
    Festival.objects.filter(pk=festival.pk).update(status="running")
    assert get_effective_status(Festival.objects.get(pk=festival.pk)) == "open"
    assert festival.pk in [item.pk for item in available_festivals(owner)]
