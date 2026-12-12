from datetime import datetime, timezone
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from applications.models import (
    Application,
    ApplicationServiceSelection,
    FeePeriod,
    FormField,
    ServiceOption,
)
from billing.calculator import calendar_cutoff, make_snapshot
from billing.services import change_paid_amount
from festivals.services import (
    _archive_applications,
    archive_festival,
    festival_action_preview,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("batch_size", [3, 500])
def test_archive_prefetch_preserves_snapshots_and_avoids_per_application_reads(
    billing_case,
    monkeypatch,
    batch_size,
):
    monkeypatch.setattr("festivals.services.ARCHIVE_PREFETCH_BATCH_SIZE", batch_size)
    _, owner, festival, first, _ = billing_case
    service = FormField.objects.create(
        festival=festival, field_type="service", label="Услуга"
    )
    option = ServiceOption.objects.create(field=service, label="Выбор", price="200")
    fee = FormField.objects.create(
        festival=festival, field_type="datefee", label="Взнос"
    )
    FeePeriod.objects.create(field=fee, amount="100")
    applications = [first] + [
        Application.objects.create(owner=owner, festival=festival, status="active")
        for _ in range(7)
    ]
    for application in applications:
        ApplicationServiceSelection.objects.create(
            application=application, option=option
        )
    at = calendar_cutoff(festival)
    saved_at = datetime(2030, 2, 1, tzinfo=timezone.utc)
    applications = list(
        Application.objects.filter(pk__in=[a.pk for a in applications]).order_by("pk")
    )
    with CaptureQueriesContext(connection) as old_queries:
        expected = []
        for application in applications:
            application.festival = festival
            expected.append(make_snapshot(application, at=at, saved_at=saved_at))
    with CaptureQueriesContext(connection) as new_queries:
        _archive_applications(festival, applications, saved_at, evaluated_at=at)
    old_reads = sum(q["sql"].lstrip().upper().startswith("SELECT") for q in old_queries)
    new_reads = sum(q["sql"].lstrip().upper().startswith("SELECT") for q in new_queries)
    assert new_reads <= 2 + 2 * ((len(applications) + batch_size - 1) // batch_size)
    assert old_reads >= new_reads * 4
    assert (
        list(
            Application.objects.filter(pk__in=[a.pk for a in applications])
            .order_by("pk")
            .values_list("financial_snapshot", flat=True)
        )
        == expected
    )


def test_archived_payment_repairs_only_incomplete_applications(billing_case):
    actor, owner, festival, app, _ = billing_case
    token = festival_action_preview(festival.pk, actor=actor, action="archive")[
        "confirmation"
    ]
    archive_festival(festival.pk, actor=actor, confirmation=token)
    app.refresh_from_db()
    original = app.financial_snapshot
    missing = Application.objects.create(
        owner=owner,
        festival=festival,
        status="withdrawn",
        financial_snapshot_current=True,
    )
    stale = Application.objects.create(
        owner=owner, festival=festival, was_submitted=True
    )
    active = Application.objects.create(
        owner=owner,
        festival=festival,
        status="active",
        financial_snapshot=original,
        financial_snapshot_current=True,
    )
    draft = Application.objects.create(owner=owner, festival=festival)
    change_paid_amount(
        festival_id=festival.pk,
        application_id=app.pk,
        actor=actor,
        action="add",
        amount="10",
        operation_id=uuid4(),
    )
    for application in (missing, stale):
        application.refresh_from_db()
        assert application.financial_snapshot_current
        assert (
            application.financial_snapshot["evaluated_at"]
            == calendar_cutoff(festival).isoformat()
        )
    active.refresh_from_db()
    draft.refresh_from_db()
    app.refresh_from_db()
    assert active.status == "archived" and active.financial_snapshot == original
    assert draft.status == "draft" and draft.financial_snapshot is None
    assert app.financial_snapshot == original and app.paid_amount == 10
