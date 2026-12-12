from copy import deepcopy
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.urls import reverse

from applications.models import FeePeriod, FormField
from applications.schema import export_schema, schema_revision
from billing.fee_locks import change_fee_lock, fee_state
from festivals.models import OrganizerTeam
from festivals.services import save_festival
from tests.billing.test_fee_lock import decide
from tests.billing.test_fee_lock import fees as fees

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def ensure_site_team(db):
    if not OrganizerTeam.objects.filter(is_site=True).exists():
        group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
        OrganizerTeam.objects.get_or_create(group=group, defaults={"is_site": True})


def save_schema(case, rows):
    actor, _, festival, _, _ = case
    return save_festival(
        festival.pk,
        actor=actor,
        changes={"_schema": rows, "_schema_revision": schema_revision(festival)},
    )


@pytest.mark.parametrize(
    "change", ["noop", "equivalent_amount", "zero", "question", "other_fee"]
)
def test_unchanged_periods_keep_identity_and_confirmation(billing_case, fees, change):
    actor, _, festival, application, question = billing_case
    fee, periods = fees
    if change == "zero":
        FeePeriod.objects.filter(pk=periods[0].pk).update(amount=0)
    if change == "other_fee":
        other = FormField.objects.create(
            festival=festival, field_type="datefee", label="Другая плата"
        )
        FeePeriod.objects.create(field=other, amount="50.00")
    old_state = fee_state(application, fee)
    old_ids = [period["id"] for period in old_state["periods"]]
    rows = export_schema(festival)
    row = next(item for item in rows if item["id"] == fee.pk)
    if change == "equivalent_amount":
        for period in row["fee_periods"]:
            period["amount"] = str(int(Decimal(period["amount"])))
    elif change == "zero":
        row["fee_periods"][0]["amount"] = "-0"
    elif change == "question":
        next(item for item in rows if item["id"] == question.pk)["label"] = (
            "Новое название вопроса"
        )
    elif change == "other_fee":
        next(item for item in rows if item["id"] == other.pk)["fee_periods"][0][
            "amount"
        ] = "75.00"
    save_schema(billing_case, rows)
    assert [
        period["id"] for period in fee_state(application, fee)["periods"]
    ] == old_ids
    assert fee_state(application, fee) == old_state
    result = change_fee_lock(
        festival_id=festival.pk,
        application_id=application.pk,
        field_id=fee.pk,
        actor=actor,
        action="lock",
        period_id=old_ids[0],
        expected_state=old_state,
    )
    assert result.changed and application.fee_locks.count() == 1


@pytest.mark.parametrize("change", ["amount", "boundary"])
def test_changed_calendar_rejects_stale_confirmation_and_keeps_lock(
    billing_case, fees, change
):
    actor, _, festival, application, _ = billing_case
    fee, periods = fees
    decide(billing_case, fee, periods[0])
    lock = application.fee_locks.get()
    before = (lock.pk, lock.amount, lock.locked_at)
    old_state = deepcopy(fee_state(application, fee))
    rows = export_schema(festival)
    period = next(item for item in rows if item["id"] == fee.pk)["fee_periods"][0]
    period["amount" if change == "amount" else "ends_on"] = (
        "101.00" if change == "amount" else "2029-12-21"
    )
    save_schema(billing_case, rows)
    with pytest.raises(ValidationError, match="Тарифы или отметка изменились"):
        change_fee_lock(
            festival_id=festival.pk,
            application_id=application.pk,
            field_id=fee.pk,
            actor=actor,
            action="replace",
            period_id=periods[1].pk,
            expected_state=old_state,
        )
    lock.refresh_from_db()
    assert (lock.pk, lock.amount, lock.locked_at) == before


@pytest.mark.parametrize("change", ["equivalent_amount", "amount", "boundary"])
def test_admin_confirmation_matches_actual_calendar(client, billing_case, fees, change):
    actor, _, festival, application, _ = billing_case
    fee, periods = fees
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    page = client.get(url)
    payload = {
        "action": "fee_lock",
        "fee_action": "lock",
        "field_id": fee.pk,
        "period_id": periods[0].pk,
        "fee_version": page.context["fee_rows"][0]["version"],
    }
    rows = export_schema(festival)
    period = next(item for item in rows if item["id"] == fee.pk)["fee_periods"][0]
    if change == "equivalent_amount":
        period["amount"] = "100"
    elif change == "amount":
        period["amount"] = "101.00"
    else:
        period["ends_on"] = "2029-12-21"
    save_schema(billing_case, rows)
    response = client.post(url, payload, HTTP_ACCEPT="application/json")
    assert response.status_code == (200 if change == "equivalent_amount" else 409)
    assert application.fee_locks.exists() == (change == "equivalent_amount")
