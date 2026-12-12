from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext

from billing import fee_locks, services
from festivals.access import require_management
from tests.billing.test_fee_lock import fees as fees

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("operation", ["payment", "fee"])
def test_locked_context_avoids_reloading_actor_and_owner(
    billing_case, fees, monkeypatch, operation
):
    actor, _, festival, application, _ = billing_case
    fee, periods = fees
    if operation == "fee":
        fee_locks.change_fee_lock(
            festival_id=festival.pk,
            application_id=application.pk,
            field_id=fee.pk,
            actor=actor,
            action="lock",
            period_id=periods[0].pk,
            expected_state=fee_locks.fee_state(application, fee),
        )
    allowed_name = "payment_allowed" if operation == "payment" else "fee_lock_allowed"
    module = services if operation == "payment" else fee_locks
    original_allowed = getattr(module, allowed_name)

    def old_access(application):
        application._state.fields_cache.pop("owner", None)
        if operation == "payment":
            application._state.fields_cache.pop("festival", None)
        return original_allowed(application)

    def perform():
        if operation == "payment":
            services.change_paid_amount(
                festival_id=festival.pk,
                application_id=application.pk,
                actor=actor,
                action="add",
                amount="1",
                operation_id=uuid4(),
            )
        else:
            fee_locks.change_fee_lock(
                festival_id=festival.pk,
                application_id=application.pk,
                field_id=fee.pk,
                actor=actor,
                action="replace",
                period_id=periods[0].pk,
                expected_state=fee_locks.fee_state(application, fee),
            )

    with monkeypatch.context() as old:
        old.setattr("festivals.access.require_management_locked", require_management)
        old.setattr(module, allowed_name, old_access)
        with CaptureQueriesContext(connection) as baseline:
            perform()
    with CaptureQueriesContext(connection) as optimized:
        perform()
    assert len(baseline) - len(optimized) >= 2


@pytest.mark.parametrize("operation", ["payment", "fee"])
def test_stale_actor_permission_cache_does_not_grant_access(
    billing_case, fees, operation
):
    actor, _, festival, application, _ = billing_case
    fee, periods = fees
    assert actor.has_perm("applications.change_application")
    group = actor.groups.get()
    group.permissions.remove(
        Permission.objects.get(
            content_type__app_label="applications", codename="change_application"
        )
    )
    with pytest.raises(PermissionDenied):
        if operation == "payment":
            services.change_paid_amount(
                festival_id=festival.pk,
                application_id=application.pk,
                actor=actor,
                action="add",
                amount="1",
                operation_id=uuid4(),
            )
        else:
            fee_locks.change_fee_lock(
                festival_id=festival.pk,
                application_id=application.pk,
                field_id=fee.pk,
                actor=actor,
                action="lock",
                period_id=periods[0].pk,
                expected_state=fee_locks.fee_state(application, fee),
            )
    application.refresh_from_db()
    assert application.paid_amount == 0 and not application.fee_locks.exists()


def test_external_management_check_reloads_stale_user(billing_case, django_user_model):
    actor, _, festival, _, _ = billing_case
    django_user_model.objects.filter(pk=actor.pk).update(is_active=False)
    assert actor.is_active
    with pytest.raises(PermissionDenied):
        require_management(actor, festival)
