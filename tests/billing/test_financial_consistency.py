from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from openpyxl import load_workbook

from applications.models import (
    Application,
    ApplicationServiceSelection,
    FeePeriod,
    FormField,
    ServiceOption,
)
from applications.services import (
    application_form,
    application_form_context,
    save_application,
)
from billing.calculator import calc_application_total
from billing.fee_locks import fee_state
from billing.models import FeeLock
from billing.registry import annotate_registry
from festivals.models import OrganizerTeam
from festivals.services import (
    archive_festival,
    festival_action_preview,
    publish_festival,
    sync_festival_states,
    unpublish_festival,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def ensure_site_team(db):
    if not OrganizerTeam.objects.filter(is_site=True).exists():
        group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
        OrganizerTeam.objects.get_or_create(group=group, defaults={"is_site": True})


@pytest.mark.parametrize(
    "case,expected",
    [
        ("before_boundary", "145.32"),
        ("after_boundary", "220.02"),
        ("hidden_option", "220.02"),
        ("hidden_field", "220.02"),
        ("locked", "120.07"),
        ("settled", "220.02"),
        ("refusal_zero", "0.00"),
        ("archived", "220.02"),
        ("restored", "230.04"),
    ],
)
def test_totals_match_across_registry_detail_form_and_export(
    client, billing_case, monkeypatch, case, expected
):
    actor, owner, festival, application, question = billing_case
    group = FormField.objects.create(
        festival=festival, field_type="service", label="Услуги"
    )
    option = ServiceOption.objects.create(
        field=group,
        label="Услуга",
        price="19.97",
        is_active=case != "hidden_option",
    )
    if case == "refusal_zero":
        option.price = 0
        option.is_opt_out = True
        option.save(update_fields=["price", "is_opt_out"])
    if case == "hidden_field":
        group.is_active = False
        group.save(update_fields=["is_active"])
    ApplicationServiceSelection.objects.create(application=application, option=option)
    fee = FormField.objects.create(
        festival=festival, field_type="datefee", label="Взнос"
    )
    first = FeePeriod.objects.create(
        field=fee, ends_on=date(2030, 1, 10), amount="125.35"
    )
    last = FeePeriod.objects.create(
        field=fee, amount="0.00" if case == "refusal_zero" else "200.05"
    )
    at = datetime(
        2030,
        1,
        10,
        16 if case == "before_boundary" else 17,
        59 if case == "before_boundary" else 0,
        tzinfo=timezone.utc,
    )
    monkeypatch.setattr("django.utils.timezone.now", lambda: at)
    if case == "locked":
        FeeLock.objects.create(
            application=application, field=fee, amount="100.10", locked_at=at
        )
    application.paid_amount = (
        Decimal("300.00") if case in ("locked", "archived") else Decimal("0.00")
    )
    if case == "settled":
        application.paid_amount = Decimal("220.02")
    application.save(update_fields=["paid_amount"])
    if case == "archived":
        at = datetime(2030, 2, 1, tzinfo=timezone.utc)
        monkeypatch.setattr("django.utils.timezone.now", lambda: at)
        sync_festival_states(at=at)
        application.refresh_from_db()
        festival.refresh_from_db()
        option.price = Decimal("999.00")
        option.save(update_fields=["price"])
        FeePeriod.objects.filter(pk=last.pk).update(amount=999)
    elif case == "restored":
        token = festival_action_preview(festival.pk, actor=actor, action="archive")[
            "confirmation"
        ]
        archive_festival(festival.pk, actor=actor, confirmation=token)
        token = festival_action_preview(festival.pk, actor=actor, action="unpublish")[
            "confirmation"
        ]
        unpublish_festival(festival.pk, actor=actor, confirmation=token)
        option.price = Decimal("29.99")
        option.save(update_fields=["price"])
        publish_festival(festival.pk, actor=actor)
        application, form = save_application(
            actor=owner,
            application_id=application.pk,
            data={
                f"field_{question.pk}": "Участник",
                f"field_{group.pk}": [str(option.pk)],
            },
            submit=True,
        )
        assert form.is_valid()
        festival.refresh_from_db()
    else:
        assert fee_state(application, fee, at=at)["current"] == (
            first.pk if case == "before_boundary" else last.pk
        )

    expected = Decimal(expected)
    total = calc_application_total(application, at=at)
    row = annotate_registry(Application.objects.filter(pk=application.pk)).get()
    assert total["total"] == row.registry_total == expected
    assert total["service_total"] == row.registry_services
    assert (
        total["due"]
        == row.registry_due
        == max(expected - application.paid_amount, Decimal(0))
    )
    assert (
        total["overpaid"]
        == row.registry_overpaid
        == max(application.paid_amount - expected, Decimal(0))
    )

    form_context = application_form_context(
        application_form(festival, application), application
    )
    if case == "archived":
        assert form_context["financial_totals"]["total"] == expected
    else:
        assert form_context["service_total"] == expected
        assert form_context["balance_due"] == total["due"]
        assert form_context["balance_overpaid"] == total["overpaid"]

    client.force_login(owner)
    detail = client.get(reverse("applications:detail", args=[application.pk]))
    assert detail.status_code == 200
    assert detail.context["financial_totals"]["total"] == expected
    client.force_login(actor)
    response = client.get(
        reverse("admin:applications_application_changelist"),
        {"festival__id__exact": festival.pk, "export": "all"},
    )
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content)).active
    headers = [cell.value for cell in sheet[1]]
    values = [cell.value for cell in sheet[2]]
    assert Decimal(str(values[headers.index("Сумма")])) == expected
    assert Decimal(str(values[headers.index("Внесено")])) == application.paid_amount
    assert (
        Decimal(str(values[headers.index("Итого")]))
        == application.paid_amount - expected
    )


def test_form_uses_one_instant_for_all_fees_and_archive_decision(billing_case):
    _, _, festival, application, _ = billing_case
    festival.start_date = date(2030, 1, 1)
    festival.end_date = date(2030, 1, 10)
    festival.save(update_fields=["start_date", "end_date"])
    for label in ("Первый тариф", "Второй тариф"):
        fee = FormField.objects.create(
            festival=festival, field_type="datefee", label=label
        )
        FeePeriod.objects.create(field=fee, ends_on=date(2030, 1, 10), amount="10")
        FeePeriod.objects.create(field=fee, amount="20")
    before = datetime(2030, 1, 10, 16, 59, 59, tzinfo=timezone.utc)
    after = datetime(2030, 1, 10, 17, tzinfo=timezone.utc)
    with patch("django.utils.timezone.now", side_effect=[before, after, after]):
        form = application_form(festival, application)
        context = application_form_context(form, application)
    assert [
        entry["fee"]["amount"] for entry in form.entries if entry["kind"] == "datefee"
    ] == [10, 10]
    assert context["service_total"] == 20
