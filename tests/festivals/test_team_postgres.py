from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Event
from uuid import uuid4

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from applications.models import Application
from billing.services import change_paid_amount
from festivals.models import Festival, OrganizerTeam

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Requires PostgreSQL"),
]


def test_membership_revocation_is_serialized_with_payment(django_user_model):
    group = Group.objects.create(name="Команда конкурентной проверки")
    team = OrganizerTeam.objects.create(group=group)
    organizer = django_user_model.objects.create_user("team-race@example.invalid")
    organizer.groups.add(group)
    organizer.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="applications", codename="change_application"
        )
    )
    owner = django_user_model.objects.create_user("team-race-owner@example.invalid")
    today = timezone.localdate()
    festival = Festival.objects.create(
        name="Конкурентная проверка",
        team=team,
        status="open",
        published_at=timezone.now(),
        start_date=today + timedelta(days=5),
        end_date=today + timedelta(days=6),
    )
    application = Application.objects.create(
        owner=owner, festival=festival, status="active"
    )
    started = Event()

    def pay():
        close_old_connections()
        try:
            started.set()
            with pytest.raises(PermissionDenied):
                change_paid_amount(
                    festival_id=festival.pk,
                    application_id=application.pk,
                    actor=organizer,
                    action="add",
                    amount=Decimal("100"),
                    operation_id=uuid4(),
                )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            organizer.groups.remove(group)
            result = pool.submit(pay)
            assert started.wait(timeout=10)
        result.result(timeout=15)
    application.refresh_from_db()
    assert application.paid_amount == 0
