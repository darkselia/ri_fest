from datetime import date, datetime, timezone

import pytest
from django.contrib.auth.models import Group

from applications.models import FormField
from festivals.models import Festival, OrganizerTeam

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr("festivals.services.timezone.now", lambda: NOW)
    return NOW


@pytest.fixture
def organizer(django_user_model):
    user = django_user_model.objects.create_user(
        "festival-organizer@example.invalid", is_staff=True
    )
    user.groups.add(Group.objects.get(name="Организаторы РИ-фест"))
    return user


@pytest.fixture
def draft():
    festival = Festival.objects.create(
        team=OrganizerTeam.objects.get(is_site=True),
        name="Синтетический фестиваль",
        start_date=date(2030, 1, 28),
        end_date=date(2030, 1, 31),
    )
    FormField.objects.create(festival=festival, label="Имя", field_type="text")
    return festival
