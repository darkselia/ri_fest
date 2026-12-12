import time
from unittest.mock import patch

import pytest
from django.core import signing
from django.urls import reverse

from applications.models import FeePeriod, FormField
from billing.models import AuditEvent, FeeLock, PaymentOperation

pytestmark = pytest.mark.django_db
JSON = {"HTTP_ACCEPT": "application/json"}


@pytest.fixture
def financial_forms(client, billing_case):
    actor, _, festival, application, _ = billing_case
    fee = FormField.objects.create(
        festival=festival, field_type="datefee", label="Взнос"
    )
    period = FeePeriod.objects.create(field=fee, amount="100.00")
    client.force_login(actor)
    url = reverse("admin:applications_application_change", args=[application.pk])
    page = client.get(url)
    return url, {
        "payment": {
            "action": "payment",
            "payment_action": "add",
            "amount": "10",
            "payment_version": page.context["payment_version"],
            "answers_version": page.context["version"],
        },
        "fee": {
            "action": "fee_lock",
            "fee_action": "lock",
            "field_id": fee.pk,
            "period_id": period.pk,
            "fee_version": page.context["fee_rows"][0]["version"],
            "answers_version": page.context["version"],
        },
    }


@pytest.mark.parametrize("operation", ["payment", "fee"])
@pytest.mark.parametrize(
    "problem",
    [
        "actor",
        "application",
        "festival",
        "owner",
        "missing_time",
        "missing_revision",
        "wrong_salt",
        "expired",
    ],
)
def test_foreign_malformed_and_expired_answer_versions_do_not_mutate(
    client, billing_case, financial_forms, operation, problem
):
    url, forms = financial_forms
    payload = forms[operation].copy()
    answers = signing.loads(payload["answers_version"], salt="applications.admin")
    if problem in ("actor", "application", "festival", "owner"):
        answers[problem] += 10000
    elif problem == "missing_time":
        del answers["updated_at"]
    elif problem == "missing_revision":
        del answers["revision"]
    salt = "billing.admin" if problem == "wrong_salt" else "applications.admin"
    if problem == "expired":
        old_time = time.time() - 3601
        with patch("django.core.signing.time.time", return_value=old_time):
            payload["answers_version"] = signing.dumps(answers, salt=salt)
    else:
        payload["answers_version"] = signing.dumps(answers, salt=salt)
    response = client.post(url, payload, **JSON)
    assert response.status_code == 409
    assert response.json()["errors"]
    billing_case[3].refresh_from_db()
    assert billing_case[3].paid_amount == 0
    assert not AuditEvent.objects.exists()
    assert not PaymentOperation.objects.exists()
    assert not FeeLock.objects.exists()


@pytest.mark.parametrize("operation", ["payment", "fee"])
@pytest.mark.parametrize("problem", ["wrong_salt", "expired"])
def test_financial_versions_keep_distinct_salts_and_expiry(
    client, billing_case, financial_forms, operation, problem
):
    url, forms = financial_forms
    payload = forms[operation].copy()
    key = "payment_version" if operation == "payment" else "fee_version"
    salt = "billing.admin" if operation == "payment" else "billing.fee.admin"
    snapshot = signing.loads(payload[key], salt=salt)
    if problem == "expired":
        old_time = time.time() - 3601
        with patch("django.core.signing.time.time", return_value=old_time):
            payload[key] = signing.dumps(snapshot, salt=salt)
    else:
        payload[key] = signing.dumps(snapshot, salt="applications.admin")
    response = client.post(url, payload, **JSON)
    assert response.status_code == 409
    billing_case[3].refresh_from_db()
    assert billing_case[3].paid_amount == 0
    assert not AuditEvent.objects.exists()
    assert not PaymentOperation.objects.exists()
    assert not FeeLock.objects.exists()


@pytest.mark.parametrize("operation", ["payment", "fee"])
def test_financial_update_preserves_old_schema_revision(
    client, billing_case, financial_forms, operation
):
    url, forms = financial_forms
    payload = forms[operation]
    original = signing.loads(payload["answers_version"], salt="applications.admin")
    question = billing_case[4]
    FormField.objects.filter(pk=question.pk).update(label="Вопрос изменён")
    response = client.post(url, payload, **JSON)
    assert response.status_code == 200
    updated = signing.loads(
        response.json()["answer_version"], salt="applications.admin"
    )
    assert updated["revision"] == original["revision"]
    saved = client.post(
        url,
        {
            "version": response.json()["answer_version"],
            f"field_{question.pk}": "Ответ",
            "_save": "1",
        },
    )
    assert saved.status_code == 409
    assert not billing_case[3].answers.exists()
