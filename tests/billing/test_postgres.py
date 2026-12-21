from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event
from uuid import uuid4

import pytest
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.urls import reverse

from applications.models import (
    Application,
    ApplicationServiceSelection,
    FeePeriod,
    FormField,
    ServiceOption,
)
from applications.schema import export_schema, hiding_state, schema_revision
from billing.models import AuditEvent, FeeLock, PaymentOperation
from billing.services import change_paid_amount
from festivals.models import Festival
from festivals.services import archive_festival, festival_action_preview, save_festival

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        connection.vendor != "postgresql", reason="Requires isolated PostgreSQL"
    ),
]


def race(operations):
    barrier = Barrier(len(operations))

    def run(operation):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            operation()
            return "ok"
        except (ValidationError, PermissionDenied):
            return "rejected"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        return list(pool.map(run, operations))


def command(case, action, amount, **kwargs):
    actor, _, festival, app, _ = case
    kwargs.setdefault("operation_id", uuid4())
    return change_paid_amount(
        festival_id=festival.pk,
        application_id=app.pk,
        actor=actor,
        action=action,
        amount=amount,
        **kwargs,
    )


def test_concurrent_additions_and_audit_chain(billing_case):
    assert race(
        [
            lambda: command(billing_case, "add", "500.10"),
            lambda: command(billing_case, "add", "250.20"),
        ]
    ) == ["ok", "ok"]
    app = billing_case[3]
    app.refresh_from_db()
    assert app.paid_amount == Decimal("750.30")
    events = list(app.payment_audit.all())
    assert len(events) == 2
    assert events[0].before == 0
    assert events[0].after == events[1].before
    assert events[1].after == app.paid_amount


def test_concurrent_replay_applies_operation_once(billing_case):
    operation_id = uuid4()
    assert race(
        [
            lambda: command(billing_case, "add", "500.10", operation_id=operation_id),
            lambda: command(billing_case, "add", "500.10", operation_id=operation_id),
        ]
    ) == ["ok", "ok"]
    app = billing_case[3]
    app.refresh_from_db()
    assert app.paid_amount == Decimal("500.10")
    assert app.payment_audit.count() == PaymentOperation.objects.count() == 1


def test_refresh_during_uncommitted_payment_keeps_safe_retry(client, billing_case):
    actor, _, festival, app, _ = billing_case
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[app.pk])
    token = client.get(url).context["payment_version"]
    operation_id = signing.loads(token, salt="billing.admin")["operation_id"]
    written, release = Event(), Event()

    def delayed_commit():
        close_old_connections()
        try:
            with transaction.atomic():
                change_paid_amount(
                    festival_id=festival.pk,
                    application_id=app.pk,
                    actor=actor,
                    action="add",
                    amount="500",
                    operation_id=operation_id,
                )
                written.set()
                assert release.wait(timeout=15)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(delayed_commit)
        try:
            assert written.wait(timeout=15)
            response = client.get(
                url,
                {"payment_status": "1"},
                HTTP_ACCEPT="application/json",
                HTTP_X_PAYMENT_VERSION=token,
            )
            assert response.status_code == 200
            assert response.json()["operation_status"] == "pending"
            assert response.json()["payment_version"] == token
        finally:
            release.set()
        future.result(timeout=15)
    repeat = client.post(
        url,
        {
            "action": "payment",
            "payment_action": "add",
            "amount": "500",
            "payment_version": token,
        },
        HTTP_ACCEPT="application/json",
    )
    assert repeat.status_code == 200
    assert "уже выполнена" in repeat.json()["message"]
    app.refresh_from_db()
    assert app.paid_amount == 500
    assert app.payment_audit.count() == PaymentOperation.objects.count() == 1


def test_same_id_across_independent_festivals_has_one_winner(
    billing_case, django_user_model
):
    _, _, festival, application, _ = billing_case
    other_owner = django_user_model.objects.create_user(
        "other-owner-operation@example.invalid"
    )
    other_actor = django_user_model.objects.create_superuser(
        "other-admin-operation@example.invalid"
    )
    other_festival = Festival.objects.create(
        team=festival.team,
        name="Другой фестиваль",
        status="open",
        start_date=festival.start_date,
        end_date=festival.end_date,
        published_at=festival.published_at,
    )
    other_application = Application.objects.create(
        owner=other_owner, festival=other_festival, status="active"
    )
    operation_id = uuid4()
    results = race(
        [
            lambda: command(billing_case, "add", "100", operation_id=operation_id),
            lambda: change_paid_amount(
                festival_id=other_festival.pk,
                application_id=other_application.pk,
                actor=other_actor,
                action="add",
                amount="100",
                operation_id=operation_id,
            ),
        ]
    )
    application.refresh_from_db()
    other_application.refresh_from_db()
    assert sorted(results) == ["ok", "rejected"]
    assert application.paid_amount + other_application.paid_amount == 100
    assert AuditEvent.objects.count() == PaymentOperation.objects.count() == 1


def test_concurrent_subtractions_cannot_overdraw(billing_case):
    command(billing_case, "add", "1000")
    results = race(
        [
            lambda: command(billing_case, "subtract", "700"),
            lambda: command(billing_case, "subtract", "700"),
        ]
    )
    assert sorted(results) == ["ok", "rejected"]
    app = billing_case[3]
    app.refresh_from_db()
    assert app.paid_amount == 300 and app.payment_audit.count() == 2


def test_concurrent_replacements_reject_stale_version(billing_case):
    results = race(
        [
            lambda: command(billing_case, "set", "100", expected_audit_id=None),
            lambda: command(billing_case, "set", "200", expected_audit_id=None),
        ]
    )
    assert sorted(results) == ["ok", "rejected"]
    assert AuditEvent.objects.count() == 1


def test_payment_racing_archive_is_serialized(billing_case):
    actor, _, festival, app, _ = billing_case
    token = festival_action_preview(festival.pk, actor=actor, action="archive")[
        "confirmation"
    ]
    results = race(
        [
            lambda: command(billing_case, "add", "100"),
            lambda: archive_festival(festival.pk, actor=actor, confirmation=token),
        ]
    )
    app.refresh_from_db()
    if results[1] == "rejected":
        # Payment changed the confirmation fingerprint; confirm the new state.
        token = festival_action_preview(festival.pk, actor=actor, action="archive")[
            "confirmation"
        ]
        archive_festival(festival.pk, actor=actor, confirmation=token)
    festival.refresh_from_db()
    assert festival.status == "archived"
    assert app.paid_amount == (100 if results[0] == "ok" else 0)
    app.refresh_from_db()
    snapshot = app.financial_snapshot
    before = app.paid_amount
    command(billing_case, "add", "1")
    app.refresh_from_db()
    assert app.paid_amount == before + 1
    assert app.financial_snapshot == snapshot


def test_archived_payment_does_not_lock_unrelated_application(billing_case):
    actor, owner, festival, application, _ = billing_case
    token = festival_action_preview(festival.pk, actor=actor, action="archive")[
        "confirmation"
    ]
    archive_festival(festival.pk, actor=actor, confirmation=token)
    application.refresh_from_db()
    other = Application.objects.create(
        owner=owner,
        festival=festival,
        status="archived",
        was_submitted=True,
        financial_snapshot=application.financial_snapshot,
        financial_snapshot_current=True,
    )
    locked, release = Event(), Event()

    def hold_other():
        close_old_connections()
        try:
            with transaction.atomic():
                Application.objects.select_for_update().get(pk=other.pk)
                locked.set()
                assert release.wait(timeout=10)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(hold_other)
        try:
            assert locked.wait(timeout=10)
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '2s'")
                command(billing_case, "add", "10")
        finally:
            release.set()
        future.result(timeout=10)
    application.refresh_from_db()
    assert application.paid_amount == 10


def test_postgres_enforces_nonnegative_amount(billing_case):
    with pytest.raises(IntegrityError), transaction.atomic():
        Application.objects.filter(pk=billing_case[3].pk).update(paid_amount=-1)


def test_price_update_racing_archive_freezes_serialized_price(billing_case):
    from billing.calculator import calc_application_total

    actor, _, festival, app, _ = billing_case
    field = FormField.objects.create(
        festival=festival, field_type="service", label="Ночь"
    )
    option = ServiceOption.objects.create(field=field, label="Первая", price=2070)
    ApplicationServiceSelection.objects.create(application=app, option=option)
    rows = export_schema(festival)
    next(row for row in rows if row["id"] == field.pk)["services"][0]["price"] = "2200"
    revision = schema_revision(festival)
    token = festival_action_preview(festival.pk, actor=actor, action="archive")[
        "confirmation"
    ]
    results = race(
        [
            lambda: save_festival(
                festival.pk,
                actor=actor,
                changes={
                    "_schema": rows,
                    "_schema_revision": revision,
                },
            ),
            lambda: archive_festival(festival.pk, actor=actor, confirmation=token),
        ]
    )
    if results[1] == "rejected":
        assert results[0] == "ok"
        token = festival_action_preview(festival.pk, actor=actor, action="archive")[
            "confirmation"
        ]
        archive_festival(festival.pk, actor=actor, confirmation=token)
    app.refresh_from_db()
    option.refresh_from_db()
    expected = 2200 if results[0] == "ok" else 2070
    assert option.price == expected
    assert calc_application_total(app)["total"] == expected
    assert Decimal(app.financial_snapshot["services"][0]["amount"]) == expected
    with pytest.raises(PermissionDenied):
        save_festival(
            festival.pk,
            actor=actor,
            changes={
                "_schema": rows,
                "_schema_revision": schema_revision(festival),
            },
        )


def test_cancelled_fee_and_payment_are_serialized(billing_case):
    from django.utils import timezone

    actor, _, festival, app, _ = billing_case
    fee = FormField.objects.create(
        festival=festival, field_type="datefee", label="Взнос"
    )
    FeePeriod.objects.create(field=fee, amount=1300)
    FeeLock.objects.create(
        application=app, field=fee, amount=1200, locked_at=timezone.now()
    )

    def cancel():
        rows = export_schema(festival)
        next(row for row in rows if row["id"] == fee.pk)["is_active"] = False
        confirmation = hiding_state(festival)
        confirmation["confirmed"] = [str(fee.pk)]
        save_festival(
            festival.pk,
            actor=actor,
            changes={
                "_schema": rows,
                "_schema_revision": schema_revision(festival),
                "_schema_hiding": confirmation,
            },
        )

    results = race([lambda: command(billing_case, "add", "500"), cancel])
    assert results[0] == "ok"
    if results[1] == "rejected":
        cancel()
    app.refresh_from_db()
    assert app.paid_amount == 500 and not app.fee_locks.exists()


def test_fee_lock_constraints_on_postgres(billing_case):
    from django.utils import timezone

    app = billing_case[3]
    field = FormField.objects.create(
        festival=billing_case[2], field_type="datefee", label="Взнос"
    )
    values = {"application": app, "field": field, "locked_at": timezone.now()}
    with pytest.raises(IntegrityError), transaction.atomic():
        FeeLock.objects.create(**values, amount=-1)
    FeeLock.objects.create(**values, amount=0)
    with pytest.raises(IntegrityError), transaction.atomic():
        FeeLock.objects.create(**values, amount=0)


def test_archived_payment_and_owner_deletion_are_serialized(billing_case):
    from accounts.services import delete_account

    actor, owner, festival, app, _ = billing_case
    token = festival_action_preview(festival.pk, actor=actor, action="archive")[
        "confirmation"
    ]
    archive_festival(festival.pk, actor=actor, confirmation=token)
    app.refresh_from_db()
    snapshot = app.financial_snapshot
    results = race(
        [
            lambda: command(billing_case, "add", "100"),
            lambda: delete_account(
                owner.pk, actor=owner, password="synthetic-billing-password-42"
            ),
        ]
    )
    assert results[1] == "ok"
    app.refresh_from_db()
    assert app.owner_id is None and app.financial_snapshot == snapshot
    assert app.paid_amount == (100 if results[0] == "ok" else 0)
    with pytest.raises(PermissionDenied):
        command(billing_case, "add", "1")
