import hashlib
import json
from copy import copy
from datetime import date
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Max, Prefetch, Q, prefetch_related_objects
from django.utils import timezone

from applications.models import Application, ApplicationServiceSelection, FormField

from .access import require_management, require_management_locked, selectable_teams
from .models import Festival

EDITABLE_FIELDS = ("name", "start_date", "end_date", "timezone")
CONFIRMATION_SALT = "festivals.confirm-action"
SYNC_BATCH_SIZE = 500
ARCHIVE_PREFETCH_BATCH_SIZE = 500


class FestivalActionConflict(ValidationError):
    pass


def metadata_revision(festival):
    data = [
        festival.pk,
        *[getattr(festival, field) for field in EDITABLE_FIELDS],
        festival.team_id,
        festival.status,
        festival.published_at,
    ]
    return hashlib.sha256(json.dumps(data, cls=DjangoJSONEncoder).encode()).hexdigest()


def check_metadata_revision(festival, revision):
    if revision != metadata_revision(festival):
        raise FestivalActionConflict(
            "Данные фестиваля изменились. Обновите страницу перед сохранением; введённые данные сохранены в форме."
        )


def moment(at=None):
    value = at if at is not None else timezone.now()
    if timezone.is_naive(value):
        raise ValueError("A timezone-aware datetime is required.")
    return value


def calendar_status(festival, at):
    local_date = at.astimezone(ZoneInfo(festival.timezone)).date()
    if local_date > festival.end_date:
        return Festival.Status.ARCHIVED
    return (
        Festival.Status.RUNNING
        if local_date >= festival.start_date
        else Festival.Status.OPEN
    )


def get_effective_status(festival, *, at=None):
    at = moment(at)
    if festival.status in (Festival.Status.DRAFT, Festival.Status.ARCHIVED):
        return festival.status
    return calendar_status(festival, at)


def assert_festival_mutable(festival, *, at=None):
    """Call after locking/reloading the festival for ordinary mutations."""
    if get_effective_status(festival, at=at) == Festival.Status.ARCHIVED:
        raise PermissionDenied("Архивный фестиваль доступен только для чтения.")


def require_permission(actor, codename):
    current = get_user_model().objects.filter(pk=actor.pk, is_active=True).first()
    if current is None or not current.has_perm(f"festivals.{codename}_festival"):
        raise PermissionDenied


def validate_calendar(festival):
    festival.full_clean(validate_constraints=False)
    errors = {}
    for field in ("start_date", "end_date"):
        if getattr(festival, field) is None:
            errors[field] = (
                f"{festival._meta.get_field(field).verbose_name}: заполните дату для публикации фестиваля."
            )
    if errors:
        raise ValidationError(errors)


def publication_errors(festival, *, at=None, schema=None, templates=None):
    from applications.schema import export_schema, readiness, template_readiness

    errors = []
    try:
        validate_calendar(festival)
    except ValidationError as error:
        errors.extend(error.messages)
    else:
        if calendar_status(festival, moment(at)) == Festival.Status.ARCHIVED:
            errors.append("Завершившийся черновик нельзя опубликовать.")
    if schema is not None:
        return [*errors, *readiness(schema)]
    if templates is None:
        templates = (
            [
                (template.name, export_schema(festival, template=template))
                for template in festival.application_templates.filter(is_active=True)
            ]
            if festival.pk
            else []
        )
    return [*errors, *template_readiness(templates)]


def _candidate(festival, changes):
    if set(changes) - {
        *EDITABLE_FIELDS,
        "_schema",
        "_templates",
        "_templates_revision",
        "_schema_revision",
        "_schema_hiding",
        "_metadata_revision",
        "team_id",
    }:
        raise ValidationError("Переданы недоступные для редактирования поля.")
    candidate = copy(festival)
    if "_metadata_revision" in changes:
        check_metadata_revision(festival, changes["_metadata_revision"])
    for field, value in changes.items():
        if field in (*EDITABLE_FIELDS, "team_id"):
            setattr(candidate, field, value)
    candidate.full_clean()
    return candidate


def _schema_update(festival, changes, actor):
    if "_schema" not in changes:
        return None
    from applications.schema import (
        check_schema_permissions,
        export_schema,
        prepare_schema,
        readiness,
        schema_revision,
        validate_hiding,
    )
    from applications.services import require_schema_permission

    require_schema_permission(actor, "view")
    if changes.get("_schema_revision") != schema_revision(festival):
        raise FestivalActionConflict(
            "Шаблон изменился. Обновите страницу перед сохранением; введённые данные сохранены в форме."
        )
    prepared, rows = prepare_schema(festival, changes["_schema"])
    check_schema_permissions(festival, prepared, actor)
    validate_hiding(festival, prepared, changes.get("_schema_hiding", {}))
    if festival.status != Festival.Status.DRAFT:
        if readiness(export_schema(festival)) and rows != export_schema(festival):
            raise PermissionDenied(
                "Перед настройкой формы верните фестиваль в черновик с подтверждением."
            )
        errors = readiness(rows)
        if errors:
            raise ValidationError(errors)
    return prepared


def _applications(festival):
    return list(
        Application.objects.select_for_update().filter(festival=festival).order_by("pk")
    )


def _return_to_drafts(applications, at):
    ids = [
        application.pk
        for application in applications
        if application.owner_id is not None
        and application.status
        in (Application.Status.ACTIVE, Application.Status.ARCHIVED)
    ]
    if ids:
        from notifications.services import cancel_draft_emails

        Application.objects.filter(pk__in=ids).update(
            status=Application.Status.DRAFT, was_submitted=True, updated_at=at
        )
        cancel_draft_emails(ids)
    return len(ids)


def _archive_applications(festival, applications, at, *, evaluated_at):
    from billing.calculator import make_snapshot
    from billing.models import FeeLock

    pending = [
        application
        for application in applications
        if (application.was_submitted or application.status != Application.Status.DRAFT)
        and (
            not application.financial_snapshot_current
            or application.financial_snapshot is None
        )
    ]
    templates = {}
    if pending:
        prefetch_related_objects(
            [festival], "application_templates__form_fields__fee_periods"
        )
        templates = {
            template.pk: template for template in festival.application_templates.all()
        }
    for start in range(0, len(pending), ARCHIVE_PREFETCH_BATCH_SIZE):
        batch = pending[start : start + ARCHIVE_PREFETCH_BATCH_SIZE]
        prefetch_related_objects(
            batch,
            Prefetch(
                "service_selections",
                queryset=ApplicationServiceSelection.objects.select_related(
                    "option__field"
                ),
            ),
            Prefetch("fee_locks", queryset=FeeLock.objects.select_related("field")),
        )

        for application in batch:
            application.festival = festival
            application.template = templates[application.template_id]
            application.financial_snapshot = make_snapshot(
                application, at=evaluated_at, saved_at=at
            )
            application.financial_snapshot_current = True
            application.was_submitted = True
            application.save(
                update_fields=[
                    "financial_snapshot",
                    "financial_snapshot_current",
                    "was_submitted",
                ]
            )
    ids = [
        item.pk
        for item in applications
        if item.owner_id is not None and item.status == Application.Status.ACTIVE
    ]
    if ids:
        Application.objects.filter(pk__in=ids).update(
            status=Application.Status.ARCHIVED, updated_at=at
        )
    return len(ids)


def synchronize_locked_festival(festival, *, at):
    """Caller holds the parent lock; account deletion uses this same transition."""
    status = get_effective_status(festival, at=at)
    if status == Festival.Status.ARCHIVED:
        from billing.calculator import calendar_cutoff

        if festival.status == Festival.Status.ARCHIVED:
            incomplete = (
                (Q(was_submitted=True) | ~Q(status=Application.Status.DRAFT))
                & (
                    Q(financial_snapshot_current=False)
                    | Q(financial_snapshot__isnull=True)
                )
            ) | Q(status=Application.Status.ACTIVE, owner__isnull=False)
            applications = list(
                Application.objects.select_for_update()
                .filter(incomplete, festival=festival)
                .order_by("pk")
            )
        else:
            applications = _applications(festival)
        _archive_applications(
            festival,
            applications,
            at,
            evaluated_at=calendar_cutoff(festival),
        )
    changed = festival.status != status
    if changed:
        festival.status = status
        festival.save(update_fields=["status"])
    return changed


def _check_action_permission(festival, actor, action, at):
    require_management(actor, festival)
    if action == "unpublish":
        require_permission(actor, "publish")
        if get_effective_status(festival, at=at) == Festival.Status.ARCHIVED:
            require_permission(actor, "restore")
    elif action in ("archive", "save"):
        require_permission(actor, "change")
        if action == "save":
            assert_festival_mutable(festival, at=at)
        elif festival.status == Festival.Status.DRAFT:
            raise ValidationError("Черновик нельзя архивировать.")
    elif action == "delete":
        require_permission(actor, "delete")
    else:
        raise ValidationError("Неизвестное действие.")


def _fingerprint(festival, applications, at):
    data = [
        [getattr(festival, field) for field in EDITABLE_FIELDS],
        festival.status,
        festival.published_at,
        festival.team_id,
        get_effective_status(festival, at=at),
        [
            [item.pk, item.owner_id, item.status, item.updated_at]
            for item in applications
        ],
    ]
    from applications.schema import schema_revision

    data.append(schema_revision(festival))
    encoded = json.dumps(data, cls=DjangoJSONEncoder, ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _confirmation_data(festival, applications, actor, action, changes, at):
    return {
        "festival": festival.pk,
        "actor": actor.pk,
        "action": action,
        "changes": json.loads(json.dumps(changes, cls=DjangoJSONEncoder)),
        "fingerprint": _fingerprint(festival, applications, at),
    }


def festival_action_preview(festival_id, *, actor, action, changes=None, at=None):
    changes = changes or {}
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        now = moment(at)
        _check_action_permission(festival, actor, action, now)
        if action == "save":
            candidate = _candidate(festival, changes)
            _schema_update(festival, changes, actor)
            validate_calendar(candidate)
            if calendar_status(candidate, now) != Festival.Status.ARCHIVED:
                raise ValidationError("Эти изменения не архивируют фестиваль.")
        elif changes:
            raise ValidationError("Действие не принимает изменения полей.")
        applications = _applications(festival)
        data = _confirmation_data(festival, applications, actor, action, changes, now)
        return {
            "festival": festival,
            "application_count": sum(
                item.owner_id is not None
                and (
                    item.status == Application.Status.ACTIVE
                    if action in ("archive", "save")
                    else item.status
                    in (Application.Status.ACTIVE, Application.Status.ARCHIVED)
                )
                for item in applications
            ),
            "total_application_count": len(applications),
            "anonymized_application_count": sum(
                item.owner_id is None for item in applications
            )
            if action == "unpublish" and festival.status != Festival.Status.DRAFT
            else 0,
            "confirmation": signing.dumps(data, salt=CONFIRMATION_SALT),
        }


def _check_confirmation(
    confirmation, festival, applications, actor, action, changes, at
):
    try:
        data = signing.loads(confirmation or "", salt=CONFIRMATION_SALT, max_age=3600)
    except signing.BadSignature:
        raise FestivalActionConflict(
            "Подтверждение недействительно. Проверьте сведения и подтвердите заново."
        ) from None
    expected = _confirmation_data(festival, applications, actor, action, changes, at)
    if data != expected:
        raise FestivalActionConflict(
            "Фестиваль или анкеты изменились. Проверьте сведения и подтвердите заново."
        )


def confirmation_changes(confirmation, *, actor, festival_id):
    """Read signed pending fields; the mutation rechecks the complete snapshot."""
    try:
        data = signing.loads(confirmation or "", salt=CONFIRMATION_SALT, max_age=3600)
        if (
            data["actor"] != actor.pk
            or data["festival"] != festival_id
            or data["action"] != "save"
        ):
            raise signing.BadSignature
        changes = data["changes"]
        for field in ("start_date", "end_date"):
            if field in changes and changes[field] is not None:
                changes[field] = date.fromisoformat(changes[field])
        return changes
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        raise FestivalActionConflict(
            "Подтверждение изменений недействительно."
        ) from None


def save_festival(festival_id, *, actor, changes, at=None, confirmation=None):
    require_permission(actor, "change" if festival_id else "add")
    with transaction.atomic():
        festival = (
            Festival.objects.select_for_update().get(pk=festival_id)
            if festival_id
            else Festival()
        )
        now = moment(at)
        actor = get_user_model().objects.select_for_update().get(pk=actor.pk)
        if not actor.is_active or not actor.has_perm(
            f"festivals.{'change' if festival_id else 'add'}_festival"
        ):
            raise PermissionDenied
        if festival_id:
            require_management_locked(actor, festival)
        team_id = changes.get("team_id", festival.team_id)
        if festival_id and team_id != festival.team_id and not actor.is_superuser:
            raise PermissionDenied
        unassigned_existing = festival_id and team_id is None and actor.is_superuser
        if not unassigned_existing and (
            not team_id or not selectable_teams(actor).filter(pk=team_id).exists()
        ):
            raise PermissionDenied("Выберите доступную команду организаторов.")
        assert_festival_mutable(festival, at=now)
        candidate = _candidate(festival, changes)
        prepared_schema = _schema_update(festival, changes, actor)
        prepared_templates = None
        if "_templates" in changes:
            from applications.schema import prepare_templates

            prepared_templates, _ = prepare_templates(
                festival, changes["_templates"], changes["_templates_revision"], actor
            )
        if festival.status != Festival.Status.DRAFT:
            validate_calendar(candidate)
            candidate.status = calendar_status(candidate, now)
            if candidate.status == Festival.Status.ARCHIVED:
                applications = _applications(festival)
                _check_confirmation(
                    confirmation, festival, applications, actor, "save", changes, now
                )
        if prepared_templates is not None:
            from applications.schema import write_templates

            if festival.pk is None:
                candidate.save()
                festival.pk = candidate.pk
            write_templates(festival, prepared_templates, actor)
        elif prepared_schema is not None:
            from applications.schema import export_schema, write_schema
            from notifications.personal import (
                queue_schema_changes,
                schema_subscriber_errors,
            )

            previous_rows = export_schema(festival) if festival.pk else []
            previous_errors = (
                schema_subscriber_errors(festival, previous_rows) if festival.pk else []
            )
            if festival.pk is None:
                candidate.save()
                festival.pk = candidate.pk
            write_schema(festival, prepared_schema, actor)
            if previous_errors:
                updated_rows = export_schema(festival)
                if previous_rows != updated_rows:
                    queue_schema_changes(previous_errors, festival, actor, updated_rows)
        if candidate.status == Festival.Status.ARCHIVED:
            _archive_applications(candidate, applications, now, evaluated_at=now)
        candidate.save()
        return candidate


def publish_festival(festival_id, *, actor, at=None):
    require_permission(actor, "publish")
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        now = moment(at)
        require_permission(actor, "publish")
        require_management(actor, festival)
        if festival.status != Festival.Status.DRAFT:
            raise ValidationError("Опубликовать можно только черновик.")
        errors = publication_errors(festival, at=now)
        if errors:
            raise ValidationError(errors)
        festival.status = calendar_status(festival, now)
        festival.published_at = festival.published_at or now
        festival.save(update_fields=["status", "published_at"])
        Application.objects.filter(festival=festival).update(
            financial_snapshot_current=False
        )
        return festival


def _confirmed_action(festival_id, *, actor, action, confirmation, at):
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        now = moment(at)
        _check_action_permission(festival, actor, action, now)
        applications = _applications(festival)
        _check_confirmation(
            confirmation, festival, applications, actor, action, {}, now
        )
        if action == "delete":
            Application.objects.filter(
                pk__in=[item.pk for item in applications]
            ).delete()
            FormField.objects.filter(festival=festival).delete()
            festival.delete()
        else:
            if action == "archive":
                from billing.calculator import calendar_cutoff

                evaluated_at = (
                    calendar_cutoff(festival)
                    if get_effective_status(festival, at=now)
                    == Festival.Status.ARCHIVED
                    else now
                )
                _archive_applications(
                    festival, applications, now, evaluated_at=evaluated_at
                )
            else:
                _return_to_drafts(applications, now)
                if festival.status != Festival.Status.DRAFT:
                    Application.objects.filter(
                        pk__in=[
                            item.pk for item in applications if item.owner_id is None
                        ]
                    ).delete()
            target = (
                Festival.Status.DRAFT
                if action == "unpublish"
                else Festival.Status.ARCHIVED
            )
            if festival.status != target:
                festival.status = target
                festival.save(update_fields=["status"])
        return festival


def unpublish_festival(festival_id, *, actor, confirmation=None, at=None):
    return _confirmed_action(
        festival_id,
        actor=actor,
        action="unpublish",
        confirmation=confirmation,
        at=at,
    )


def archive_festival(festival_id, *, actor, confirmation=None, at=None):
    return _confirmed_action(
        festival_id,
        actor=actor,
        action="archive",
        confirmation=confirmation,
        at=at,
    )


def delete_festival(festival_id, *, actor, confirmation=None, at=None):
    return _confirmed_action(
        festival_id,
        actor=actor,
        action="delete",
        confirmation=confirmation,
        at=at,
    )


def sync_festival_states(*, at=None):
    changed = 0
    candidates = Festival.objects.filter(status__in=["open", "running"])
    last_id = candidates.aggregate(max_id=Max("pk"))["max_id"]
    if last_id is None:
        return changed
    after_id = 0
    while True:
        ids = list(
            candidates.filter(pk__gt=after_id, pk__lte=last_id)
            .order_by("pk")
            .values_list("pk", flat=True)[:SYNC_BATCH_SIZE]
        )
        if not ids:
            break
        after_id = ids[-1]
        for festival_id in ids:
            with transaction.atomic():
                festival = (
                    Festival.objects.select_for_update().filter(pk=festival_id).first()
                )
                if festival is None:
                    continue
                # The state may have changed while this worker waited for the lock.
                changed += synchronize_locked_festival(festival, at=moment(at))
    return changed
