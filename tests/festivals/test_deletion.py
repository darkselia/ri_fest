from datetime import datetime, timezone

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.deletion import ProtectedError
from django.urls import reverse

from applications.models import (
    Application,
    ApplicationServiceSelection,
    FormField,
    ServiceOption,
)
from content.models import ContentFile, Page, PageBlock, PageVersion
from festivals.models import Festival
from festivals.services import (
    FestivalActionConflict,
    archive_festival,
    delete_festival,
    festival_action_preview,
    publish_festival,
    unpublish_festival,
)

pytestmark = pytest.mark.django_db


def test_deleting_festival_preserves_published_page_image(
    draft, organizer, client, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    image = ContentFile.objects.create(
        name="Проверка",
        original_name="test.png",
        file=SimpleUploadedFile("test.png", b"image"),
    )
    page = Page.objects.create(slug="festival-image", published_slug="festival-image")
    version = PageVersion.objects.create(page=page, state="published", title="Страница")
    block = PageBlock.objects.create(
        version=version, position=0, kind="image", file=image
    )
    card = PageBlock.objects.create(
        version=version, position=1, kind="festival", festival=draft
    )
    image_url = reverse("content_page_file", args=[page.pk, block.pk])

    delete_festival(
        draft.pk, actor=organizer, confirmation=token(draft, organizer, "delete")
    )

    card.refresh_from_db()
    assert card.festival_id is None
    assert client.get(reverse("content_page", args=[page.slug])).status_code == 200
    response = client.get(image_url)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"image"


def token(festival, actor, action):
    return festival_action_preview(festival.pk, actor=actor, action=action)[
        "confirmation"
    ]


@pytest.mark.parametrize("state", ["draft", "open", "running", "archived"])
@pytest.mark.parametrize("action", ["unpublish", "archive"])
def test_confirmed_transition_returns_owned_applications_only(
    draft, organizer, now, django_user_model, state, action
):
    if action == "archive" and state == "draft":
        with pytest.raises(ValidationError, match="Черновик нельзя"):
            festival_action_preview(draft.pk, actor=organizer, action=action)
        return
    Festival.objects.filter(pk=draft.pk).update(
        status=state, published_at=now if state != "draft" else None
    )
    owner = django_user_model.objects.create_user("history@example.invalid")
    records = [
        Application.objects.create(owner=owner, festival=draft, status=status)
        for status in ("active", "withdrawn", "draft")
    ]
    anonymous = Application.objects.create(
        festival=draft, status="active", anonymized_at=now
    )
    before = list(Application.objects.order_by("pk").values())
    preview = festival_action_preview(draft.pk, actor=organizer, action=action)
    assert preview["application_count"] == 1
    assert preview["total_application_count"] == 4
    assert list(Application.objects.order_by("pk").values()) == before
    operation = unpublish_festival if action == "unpublish" else archive_festival
    operation(draft.pk, actor=organizer, confirmation=preview["confirmation"])
    for record in records:
        record.refresh_from_db()
        original = next(item for item in before if item["id"] == record.pk)
        assert record.status == (
            ("archived" if action == "archive" else "draft")
            if original["status"] == "active"
            else original["status"]
        )
        assert record.created_at == original["created_at"]
        assert record.owner_id == owner.pk
    if action == "unpublish" and state != "draft":
        assert not Application.objects.filter(pk=anonymous.pk).exists()
    else:
        anonymous.refresh_from_db()
        assert anonymous.status == "active" and anonymous.owner_id is None
    draft.refresh_from_db()
    assert draft.status == ("draft" if action == "unpublish" else "archived")
    after = list(Application.objects.order_by("pk").values())
    if state != draft.status:
        with pytest.raises(FestivalActionConflict):
            operation(draft.pk, actor=organizer, confirmation=preview["confirmation"])
    operation(draft.pk, actor=organizer, confirmation=token(draft, organizer, action))
    assert list(Application.objects.order_by("pk").values()) == after


def test_unpublish_deletes_anonymized_history_and_preserves_owned_withdrawals(
    draft, organizer, now, django_user_model
):
    from billing.models import AuditEvent, FeeLock
    from notifications.models import NotificationDelivery, NotificationEvent

    publish_festival(draft.pk, actor=organizer)
    owner = django_user_model.objects.create_user("ri-unpublish-owner@example.invalid")
    withdrawn = Application.objects.create(
        owner=owner, festival=draft, status="withdrawn"
    )
    other_festival = Festival.objects.create(name="Другой фестиваль")
    other = Application.objects.create(
        festival=other_festival, status="withdrawn", anonymized_at=now
    )
    field = FormField.objects.create(
        festival=draft, field_type="datefee", label="Взнос"
    )
    service = FormField.objects.create(
        festival=draft, field_type="service", label="Услуга"
    )
    option = ServiceOption.objects.create(field=service, label="Место", price=100)
    records = [
        Application.objects.create(
            festival=draft, status=status, anonymized_at=now, paid_amount=100
        )
        for status in ("active", "withdrawn", "archived")
    ]
    application = records[0]
    selection = ApplicationServiceSelection.objects.create(
        application=application, option=option
    )
    lock = FeeLock.objects.create(
        application=application, field=field, amount=100, locked_at=now
    )
    audit = AuditEvent.objects.create(
        application=application, actor=organizer, action="add", before=0, after=100
    )
    event = NotificationEvent.objects.create(
        application=application, event_type="updated"
    )
    delivery = NotificationDelivery.objects.create(
        event=event, recipient=organizer, channel="email"
    )
    preview = festival_action_preview(draft.pk, actor=organizer, action="unpublish")
    assert preview["anonymized_application_count"] == 3
    assert Application.objects.filter(pk__in=[item.pk for item in records]).count() == 3

    unpublish_festival(draft.pk, actor=organizer, confirmation=preview["confirmation"])

    assert not Application.objects.filter(pk__in=[item.pk for item in records]).exists()
    assert not ApplicationServiceSelection.objects.filter(pk=selection.pk).exists()
    assert not FeeLock.objects.filter(pk=lock.pk).exists()
    assert not AuditEvent.objects.filter(pk=audit.pk).exists()
    assert not NotificationEvent.objects.filter(pk=event.pk).exists()
    assert not NotificationDelivery.objects.filter(pk=delivery.pk).exists()
    assert Application.objects.filter(pk=other.pk).exists()
    withdrawn.refresh_from_db()
    assert withdrawn.status == "withdrawn" and withdrawn.owner_id == owner.pk


def test_unpublish_rolls_back_when_anonymized_deletion_fails(
    draft, organizer, now, django_user_model, monkeypatch
):
    from applications.models import ApplicationQuerySet

    publish_festival(draft.pk, actor=organizer)
    owner = django_user_model.objects.create_user("ri-rollback@example.invalid")
    active = Application.objects.create(owner=owner, festival=draft, status="active")
    anonymous = Application.objects.create(
        festival=draft, status="withdrawn", anonymized_at=now
    )
    confirmation = token(draft, organizer, "unpublish")

    def fail(_queryset):
        raise RuntimeError("synthetic deletion failure")

    monkeypatch.setattr(ApplicationQuerySet, "delete", fail)
    with pytest.raises(RuntimeError, match="synthetic"):
        unpublish_festival(draft.pk, actor=organizer, confirmation=confirmation)
    active.refresh_from_db()
    draft.refresh_from_db()
    assert active.status == "active" and draft.status == "open"
    assert Application.objects.filter(pk=anonymous.pk).exists()


def test_permanent_delete_preserves_users_and_other_festivals(
    draft, organizer, now, django_user_model
):
    owner = django_user_model.objects.create_user("owner@example.invalid")
    other = Festival.objects.create(name="Другой фестиваль")
    own = Application.objects.create(owner=owner, festival=draft)
    preserved = Application.objects.create(owner=owner, festival=other)
    removed_field = FormField.objects.create(
        festival=draft, field_type="service", label="Проживание"
    )
    kept_field = FormField.objects.create(
        festival=other, field_type="service", label="Проживание"
    )
    removed_option = ServiceOption.objects.create(
        field=removed_field, label="Ночь", price="100.10"
    )
    kept_option = ServiceOption.objects.create(
        field=kept_field, label="Ночь", price="100.10"
    )
    removed_selection = ApplicationServiceSelection.objects.create(
        application=own, option=removed_option
    )
    kept_selection = ApplicationServiceSelection.objects.create(
        application=preserved, option=kept_option
    )
    with pytest.raises(ProtectedError):
        draft.delete()
    preview = festival_action_preview(draft.pk, actor=organizer, action="delete")
    assert preview["application_count"] == 0
    assert preview["total_application_count"] == 1
    original_pk = draft.pk
    delete_festival(original_pk, actor=organizer, confirmation=preview["confirmation"])
    assert not Festival.objects.filter(pk=original_pk).exists()
    assert not Application.objects.filter(pk=own.pk).exists()
    assert not ApplicationServiceSelection.objects.filter(
        pk=removed_selection.pk
    ).exists()
    assert not ServiceOption.objects.filter(pk=removed_option.pk).exists()
    assert not FormField.objects.filter(pk=removed_field.pk).exists()
    assert ApplicationServiceSelection.objects.filter(
        pk=kept_selection.pk, option=kept_option, application=preserved
    ).exists()
    assert ServiceOption.objects.filter(pk=kept_option.pk, field=kept_field).exists()
    assert FormField.objects.filter(pk=kept_field.pk, festival=other).exists()
    assert Application.objects.filter(pk=preserved.pk, owner=owner).exists()
    assert django_user_model.objects.filter(pk=owner.pk).exists()


@pytest.mark.parametrize("change", ["new", "replace", "status", "festival"])
def test_stale_confirmation_rejects_changed_composition(
    draft, organizer, now, django_user_model, change
):
    owner = django_user_model.objects.create_user("changing@example.invalid")
    application = Application.objects.create(
        owner=owner, festival=draft, status="active"
    )
    preview = festival_action_preview(draft.pk, actor=organizer, action="unpublish")
    if change == "new":
        Application.objects.create(owner=owner, festival=draft, status="active")
    elif change == "replace":
        application.delete()
        Application.objects.create(owner=owner, festival=draft, status="active")
    elif change == "status":
        application.status = "withdrawn"
        application.save()
    else:
        Festival.objects.filter(pk=draft.pk).update(name="Изменено")
    before = list(Application.objects.order_by("pk").values())
    with pytest.raises(FestivalActionConflict):
        unpublish_festival(
            draft.pk, actor=organizer, confirmation=preview["confirmation"]
        )
    assert list(Application.objects.order_by("pk").values()) == before


@pytest.mark.parametrize("action", ["archive", "unpublish", "delete"])
def test_actions_require_fresh_permission_and_valid_confirmation(
    draft, organizer, now, django_user_model, action
):
    publish_festival(draft.pk, actor=organizer)
    preview = token(draft, organizer, action)
    operation = {
        "archive": archive_festival,
        "unpublish": unpublish_festival,
        "delete": delete_festival,
    }[action]
    for invalid in (None, preview + "tampered"):
        with pytest.raises(FestivalActionConflict):
            operation(draft.pk, actor=organizer, confirmation=invalid)
    other = django_user_model.objects.create_superuser("other-admin@example.invalid")
    with pytest.raises(FestivalActionConflict):
        operation(draft.pk, actor=other, confirmation=preview)
    organizer.groups.clear()
    with pytest.raises(PermissionDenied):
        operation(draft.pk, actor=organizer, confirmation=preview)
    assert Festival.objects.filter(pk=draft.pk, status="open").exists()


@pytest.mark.parametrize("action", ["archive", "delete"])
def test_transition_rollback_restores_applications(
    draft, organizer, now, django_user_model, monkeypatch, action
):
    publish_festival(draft.pk, actor=organizer)
    owner = django_user_model.objects.create_user("rollback@example.invalid")
    Application.objects.create(owner=owner, festival=draft, status="active")
    before = list(Application.objects.values())
    preview = token(draft, organizer, action)

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(Festival, "save" if action == "archive" else "delete", fail)
    operation = archive_festival if action == "archive" else delete_festival
    with pytest.raises(RuntimeError, match="synthetic"):
        operation(draft.pk, actor=organizer, confirmation=preview)
    assert list(Application.objects.values()) == before
    assert Festival.objects.get(pk=draft.pk).status == "open"


def test_confirmation_is_bound_to_action_and_target(draft, organizer, now):
    other = Festival.objects.create(name="Другая запись", team=draft.team)
    preview = token(draft, organizer, "unpublish")
    with pytest.raises(FestivalActionConflict):
        delete_festival(draft.pk, actor=organizer, confirmation=preview)
    with pytest.raises(FestivalActionConflict):
        unpublish_festival(other.pk, actor=organizer, confirmation=preview)


def test_archive_clock_change_invalidates_confirmation(draft, organizer, now):
    publish_festival(draft.pk, actor=organizer)
    preview = token(draft, organizer, "unpublish")
    with pytest.raises(FestivalActionConflict):
        unpublish_festival(
            draft.pk,
            actor=organizer,
            confirmation=preview,
            at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        )
