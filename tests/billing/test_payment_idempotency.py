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


@pytest.mark.parametrize(
    "action,confirmation",
    [
        ("add", "Прибавлено 100,00 ₽"),
        ("subtract", "Вычтено 100,00 ₽"),
        ("set", "Внесённая сумма установлена: 100,00 ₽"),
    ],
)
def test_refresh_reports_the_specific_completed_operation(
    client, billing_case, action, confirmation
):
    actor, _, _, application, _ = billing_case
    Application.objects.filter(pk=application.pk).update(paid_amount=Decimal("1000"))
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    token = client.get(url).context["payment_version"]
    payload = {
        "action": "payment",
        "payment_action": action,
        "amount": "100",
        "payment_version": token,
    }
    initial = client.post(url, payload, **JSON)
    assert initial.status_code == 200
    assert confirmation in initial.json()["message"]
    pay(billing_case, uuid4(), amount="20")
    response = client.get(
        url, {"payment_status": "1"}, HTTP_X_PAYMENT_VERSION=token, **JSON
    )
    assert response.status_code == 200
    assert response.json()["operation_status"] == "completed"
    assert response.json()["operation_action"] == action
    assert response.json()["operation_amount"] == "100,00"
    assert confirmation in response.json()["message"]
    assert response.json()["payment_version"] != token
    assert PaymentOperation.objects.count() == 2


def test_refresh_pending_keeps_entire_signed_version_after_other_payment(
    client, billing_case
):
    actor, _, _, application, _ = billing_case
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    original = client.get(url).context["payment_version"]
    pay(billing_case, uuid4())
    response = client.get(
        url, {"payment_status": "1"}, HTTP_X_PAYMENT_VERSION=original, **JSON
    )
    assert response.json()["operation_status"] == "pending"
    assert response.json()["payment_version"] == original


def test_refresh_rejects_invalid_and_foreign_signed_versions(
    client, billing_case, django_user_model
):
    actor, _, festival, application, _ = billing_case
    other_actor = django_user_model.objects.create_superuser(
        "other-operation@example.invalid"
    )
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    version = client.get(url).context["payment_version"]
    other_id = uuid4()
    change_paid_amount(
        festival_id=festival.pk,
        application_id=application.pk,
        actor=other_actor,
        action="add",
        amount="333",
        operation_id=other_id,
    )
    snapshot = signing.loads(version, salt="billing.admin")
    foreign = signing.dumps({**snapshot, "actor": other_actor.pk}, salt="billing.admin")
    for token in ("invalid", foreign):
        response = client.get(
            url, {"payment_status": "1"}, HTTP_X_PAYMENT_VERSION=token, **JSON
        )
        assert response.status_code == 409
        assert "operation_action" not in response.json()
        assert "operation_amount" not in response.json()
    same_actor_foreign_operation = signing.dumps(
        {**snapshot, "operation_id": str(other_id)}, salt="billing.admin"
    )
    response = client.get(
        url,
        {"payment_status": "1"},
        HTTP_X_PAYMENT_VERSION=same_actor_foreign_operation,
        **JSON,
    )
    assert response.json()["operation_status"] == "pending"
    assert "operation_amount" not in response.json()


def test_refresh_can_confirm_old_signed_payment(client, billing_case):
    actor, _, _, application, _ = billing_case
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    token = client.get(url).context["payment_version"]
    snapshot = signing.loads(token, salt="billing.admin")
    assert (
        client.post(
            url,
            {
                "action": "payment",
                "payment_action": "add",
                "amount": "100",
                "payment_version": token,
            },
            **JSON,
        ).status_code
        == 200
    )
    with patch("django.core.signing.time.time", return_value=100):
        old_token = signing.dumps(snapshot, salt="billing.admin")
    response = client.get(
        url, {"payment_status": "1"}, HTTP_X_PAYMENT_VERSION=old_token, **JSON
    )
    assert response.status_code == 200
    assert response.json()["operation_status"] == "completed"
    assert response.json()["operation_amount"] == "100,00"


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
