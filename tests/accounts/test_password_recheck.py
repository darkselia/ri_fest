from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from django.core.exceptions import ValidationError
from django.db import close_old_connections, transaction
from django.urls import reverse

import accounts.views as account_views
from accounts.models import User
from accounts.services import change_email, delete_account


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["email", "delete"])
def test_password_change_before_service_rejects_old_password(
    client, member, monkeypatch, operation
):
    client.force_login(member)
    name = "change_email" if operation == "email" else "delete_account"
    original = getattr(account_views, name)

    def change_password_first(*args, **kwargs):
        current = User.objects.get(pk=member.pk)
        current.set_password("new-synthetic-password")
        current.save(update_fields=["password"])
        return original(*args, **kwargs)

    monkeypatch.setattr(account_views, name, change_password_first)
    data = {"current_password": "synthetic-account-password-42"}
    if operation == "email":
        data["new_email"] = "new@example.invalid"
    response = client.post(
        reverse("accounts:email_change" if operation == "email" else "accounts:delete"),
        data,
    )
    form = response.context["email_change_form" if operation == "email" else "form"]
    assert response.status_code == 200 and "current_password" in form.errors
    member.refresh_from_db()
    assert member.email == "member@example.invalid" and member.check_password(
        "new-synthetic-password"
    )


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["email", "delete"])
def test_concurrent_password_change_prevents_sensitive_operation(member, operation):
    started = Event()

    def attempt():
        close_old_connections()
        try:
            started.set()
            with pytest.raises(ValidationError, match="Текущий пароль неверен"):
                if operation == "email":
                    change_email(
                        member.pk,
                        "new@example.invalid",
                        "synthetic-account-password-42",
                    )
                else:
                    delete_account(
                        member.pk,
                        actor=member,
                        password="synthetic-account-password-42",
                    )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=member.pk)
            locked.set_password("new-synthetic-password")
            locked.save(update_fields=["password"])
            future = pool.submit(attempt)
            assert started.wait(5)
        future.result(timeout=15)
    member.refresh_from_db()
    assert member.email == "member@example.invalid" and member.check_password(
        "new-synthetic-password"
    )
