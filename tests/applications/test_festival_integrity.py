from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from applications.models import (
    Application,
    ApplicationAnswer,
    ApplicationServiceSelection,
    FormField,
    ServiceOption,
)
from applications.services import save_application, save_organizer_application
from billing.models import FeeLock
from festivals.management.commands import seed_demo_data
from festivals.models import Festival

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("kind", ["answer", "service", "fee"])
def test_seed_link_check_rejects_cross_festival_bulk_data(cabinet, kind):
    owner, _, festival, field, _, option = cabinet
    app = Application.objects.create(owner=owner, festival=festival)
    other = Festival.objects.create(name="Другой фестиваль")
    foreign = FormField.objects.create(festival=other, field_type="text", label="Чужой")
    foreign_service = FormField.objects.create(
        festival=other, field_type="service", label="Услуга"
    )
    foreign_option = ServiceOption.objects.create(field=foreign_service, label="Место")
    foreign_fee = FormField.objects.create(
        festival=other, field_type="datefee", label="Плата"
    )
    fee = FormField.objects.create(
        festival=festival, field_type="datefee", label="Взнос"
    )
    ApplicationAnswer.objects.bulk_create(
        [ApplicationAnswer(application=app, field=field, value="Ответ")]
    )
    ApplicationServiceSelection.objects.bulk_create(
        [ApplicationServiceSelection(application=app, option=option)]
    )
    FeeLock.objects.bulk_create(
        [FeeLock(application=app, field=fee, amount=1, locked_at=timezone.now())]
    )
    seed_demo_data.validate_demo_links(festival)
    if kind == "answer":
        bad = ApplicationAnswer(application=app, field=foreign, value="Чужой ответ")
    elif kind == "service":
        bad = ApplicationServiceSelection(application=app, option=foreign_option)
    else:
        bad = FeeLock(
            application=app, field=foreign_fee, amount=1, locked_at=timezone.now()
        )
    with pytest.raises(ValidationError):
        bad.clean()
    type(bad).objects.bulk_create([bad])
    with pytest.raises(CommandError, match="другим фестивалем"):
        seed_demo_data.validate_demo_links(festival)


def test_demo_seed_rolls_back_on_invalid_bulk_link(
    settings, monkeypatch, django_user_model
):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    foreign_festival = Festival.objects.create(name="Не удалять")
    foreign = FormField.objects.create(
        festival=foreign_festival, field_type="text", label="Чужой"
    )
    original = seed_demo_data.validate_demo_links

    def inject_foreign(festival):
        application = Application.objects.filter(festival=festival).first()
        ApplicationAnswer.objects.bulk_create(
            [ApplicationAnswer(application=application, field=foreign, value="Чужой")]
        )
        original(festival)

    monkeypatch.setattr(seed_demo_data, "validate_demo_links", inject_foreign)
    with pytest.raises(CommandError, match="другим фестивалем"):
        call_command("seed_demo_data", mode="add", apply=True, stdout=StringIO())
    assert not Festival.objects.filter(is_demo_seed=True).exists()
    assert Festival.objects.filter(pk=foreign_festival.pk).exists()
    assert not ApplicationAnswer.objects.filter(field=foreign).exists()


@pytest.mark.parametrize("organizer", [False, True])
def test_saved_application_rejects_foreign_question(
    cabinet, django_user_model, organizer
):
    owner, _, festival, field, _, _ = cabinet
    foreign = FormField.objects.create(
        festival=Festival.objects.create(name="Другой"),
        field_type="text",
        label="Чужой",
    )
    data = {f"field_{field.pk}": "Ответ", f"field_{foreign.pk}": "Чужой ответ"}
    with pytest.raises(ValidationError, match="неизвестные поля"):
        if organizer:
            actor = django_user_model.objects.create_superuser(
                "ri004-admin@example.invalid"
            )
            save_organizer_application(
                actor=actor, festival_id=festival.pk, owner_id=owner.pk, data=data
            )
        else:
            save_application(actor=owner, festival_id=festival.pk, data=data)
    assert not Application.objects.filter(owner=owner, festival=festival).exists()
