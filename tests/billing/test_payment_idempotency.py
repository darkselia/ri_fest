from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.auth.models import Group
from django.core import signing
from django.core.exceptions import ValidationError
from django.urls import reverse

from applications.models import Application
from billing.models import AuditEvent, PaymentOperation
from billing.services import change_paid_amount
from festivals.models import OrganizerTeam

pytestmark = pytest.mark.django_db
JSON = {"HTTP_ACCEPT": "application/json"}


@pytest.fixture(autouse=True)
def ensure_site_team(db):
    if not OrganizerTeam.objects.filter(is_site=True).exists():
        group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
        OrganizerTeam.objects.get_or_create(group=group, defaults={"is_site": True})


def pay(case, operation_id, *, action="add", amount="100.00", **kwargs):
    actor, _, festival, application, _ = case
    return change_paid_amount(
        festival_id=festival.pk,
        application_id=application.pk,
        actor=actor,
        action=action,
        amount=amount,
        operation_id=operation_id,
        **kwargs,
    )


def test_same_and_distinct_ids_and_changed_parameters(billing_case):
    application = billing_case[3]
    first, second = uuid4(), uuid4()
    assert pay(billing_case, first).changed
    assert pay(billing_case, first).replayed
    assert pay(billing_case, second).changed
    with pytest.raises(ValidationError, match="другими данными"):
        pay(billing_case, first, amount="200")
    with pytest.raises(ValidationError, match="другими данными"):
        pay(billing_case, first, action="subtract")
    application.refresh_from_db()
    assert application.paid_amount == Decimal("200.00")
    assert application.payment_audit.count() == 2
    assert application.payment_operations.count() == 2


@pytest.mark.parametrize("operation_id", [None, "invalid"])
def test_invalid_operation_id_is_rejected(billing_case, operation_id):
    with pytest.raises(ValidationError, match="подтвердить операцию"):
        pay(billing_case, operation_id)
    assert not AuditEvent.objects.exists()
    assert not PaymentOperation.objects.exists()


def test_noop_and_set_replay_keep_their_original_meaning(billing_case):
    application = billing_case[3]
    no_op = uuid4()
    assert not pay(
        billing_case, no_op, action="set", amount="0", expected_audit_id=None
    ).changed
    pay(billing_case, uuid4())
    assert pay(
        billing_case, no_op, action="set", amount="0", expected_audit_id=None
    ).replayed
    application.refresh_from_db()
    assert application.paid_amount == 100 and application.payment_audit.count() == 1
    with pytest.raises(ValidationError, match="Оплата изменилась"):
        pay(billing_case, uuid4(), action="set", amount="10", expected_audit_id=None)
    assert application.payment_operations.count() == 2


def test_audit_failure_rolls_back_operation_id_too(billing_case):
    operation_id = uuid4()
    with patch("billing.services.AuditEvent.objects.create", side_effect=RuntimeError):
        with pytest.raises(RuntimeError):
            pay(billing_case, operation_id)
    assert not PaymentOperation.objects.filter(pk=operation_id).exists()
    assert pay(billing_case, operation_id).changed


def test_operation_id_is_bound_to_actor_and_application(
    billing_case, django_user_model
):
    actor, owner, festival, application, _ = billing_case
    operation_id = uuid4()
    pay(billing_case, operation_id)
    other_actor = django_user_model.objects.create_superuser(
        "operation-admin@example.invalid"
    )
    other = Application.objects.create(owner=owner, festival=festival, status="active")
    for override in ({"actor": other_actor}, {"application_id": other.pk}):
        values = {
            "festival_id": festival.pk,
            "application_id": application.pk,
            "actor": actor,
            "action": "add",
            "amount": "100",
            "operation_id": operation_id,
        }
        values.update(override)
        with pytest.raises(ValidationError, match="другими данными"):
            change_paid_amount(**values)
    assert other.paid_amount == 0 and AuditEvent.objects.count() == 1


def test_lost_response_replay_does_not_hide_changed_answers(client, billing_case):
    actor, _, _, application, _ = billing_case
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    page = client.get(url)
    payload = {
        "action": "payment",
        "payment_action": "add",
        "amount": "100",
        "payment_version": page.context["payment_version"],
        "answers_version": page.context["version"],
    }
    assert client.post(url, payload, **JSON).status_code == 200
    application.refresh_from_db()
    Application.objects.filter(pk=application.pk).update(
        updated_at=application.updated_at + timedelta(seconds=1)
    )
    replay = client.post(url, payload, **JSON)
    assert replay.status_code == 200
    assert replay.json()["answer_version"] is None
    assert replay.json()["warning"]
    assert "уже выполнена" in replay.json()["message"]
    assert replay.json()["amount_display"] == "100,00"
    assert AuditEvent.objects.count() == PaymentOperation.objects.count() == 1


def test_refresh_before_delayed_payment_keeps_operation_id(client, billing_case):
    actor, _, _, application, _ = billing_case
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    page = client.get(url)
    original = page.context["payment_version"]
    refresh = client.get(
        url, {"payment_status": "1"}, HTTP_X_PAYMENT_VERSION=original, **JSON
    )
    refreshed = refresh.json()["payment_version"]
    assert (
        signing.loads(original, salt="billing.admin")["operation_id"]
        == signing.loads(refreshed, salt="billing.admin")["operation_id"]
    )
    payload = {"action": "payment", "payment_action": "add", "amount": "100"}
    assert (
        client.post(url, {**payload, "payment_version": original}, **JSON).status_code
        == 200
    )
    replay = client.post(url, {**payload, "payment_version": refreshed}, **JSON)
    assert replay.status_code == 200 and "уже выполнена" in replay.json()["message"]
    assert AuditEvent.objects.count() == PaymentOperation.objects.count() == 1
    refresh = client.get(
        url, {"payment_status": "1"}, HTTP_X_PAYMENT_VERSION=original, **JSON
    )
    assert (
        signing.loads(refresh.json()["payment_version"], salt="billing.admin")[
            "operation_id"
        ]
        != signing.loads(original, salt="billing.admin")["operation_id"]
    )


def test_non_js_payment_replay_is_idempotent(client, billing_case):
    actor, _, _, application, _ = billing_case
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    page = client.get(url)
    payload = {
        "action": "payment",
        "payment_action": "add",
        "amount": "100",
        "payment_version": page.context["payment_version"],
    }
    assert client.post(url, payload).status_code == 302
    assert client.post(url, payload).status_code == 302
    application.refresh_from_db()
    assert application.paid_amount == 100
    assert application.payment_audit.count() == 1
