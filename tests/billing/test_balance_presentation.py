from decimal import Decimal

import pytest
from django.urls import reverse

from applications.models import FeePeriod, FormField
from festivals.services import archive_festival, festival_action_preview

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "paid,state,label,amount",
    [
        ("250.00", "due", "К доплате", "1 000,25 ₽"),
        ("1250.25", "settled", "Полностью оплачено", ""),
        ("1550.75", "overpaid", "Переплата", "300,50 ₽"),
    ],
)
def test_balance_matches_cabinet_admin_and_ajax(
    client, billing_case, paid, state, label, amount
):
    actor, owner, festival, application, _ = billing_case
    fee = FormField.objects.create(
        festival=festival, field_type="datefee", label="Взнос"
    )
    FeePeriod.objects.create(field=fee, amount="1250.25")
    application.paid_amount = Decimal(paid)
    application.save(update_fields=["paid_amount"])
    token = festival_action_preview(festival.pk, actor=actor, action="archive")[
        "confirmation"
    ]
    archive_festival(festival.pk, actor=actor, confirmation=token)

    client.force_login(owner)
    detail = client.get(reverse("applications:detail", args=[application.pk]))
    assert detail.status_code == 200
    balance = detail.context["financial_totals"]["balance"]
    assert (
        balance["state"],
        balance["label"],
        balance["amount_display"].replace("\xa0", " "),
    ) == (state, label, amount)
    assert label in detail.text and f'data-balance-state="{state}"' in detail.text
    dashboard = client.get(reverse("accounts:home"))
    assert dashboard.context["cards"][0]["financial_totals"]["balance"] == balance
    assert label in dashboard.text

    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    admin = client.get(url)
    assert admin.context["financial_totals"]["balance"] == balance
    response = client.get(url, {"payment_status": "1"}, HTTP_ACCEPT="application/json")
    data = response.json()
    assert (
        data["balance_state"],
        data["balance_label"],
        data["balance_amount_display"],
    ) == (balance["state"], balance["label"], balance["amount_display"])
    assert data["paid_kopecks"] == str(int(Decimal(paid) * 100))
    assert data["payment_version"]
