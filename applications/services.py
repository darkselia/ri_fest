from decimal import Decimal
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import prefetch_related_objects

from festivals.models import Festival
from festivals.services import get_effective_status, moment

from .forms import display_date
from .models import (
    Application,
    ApplicationAnswer,
    ApplicationCreation,
    ApplicationServiceSelection,
    FormField,
)

CHOICE_TYPES = (FormField.Type.SINGLE, FormField.Type.MULTI)


class ApplicationAlreadyCreated(Exception):
    def __init__(self, application_id):
        self.application_id = application_id
        super().__init__("Анкета уже создана.")


def used_option_ids(field):
    used = set()
    for value in field.answers.values_list("value", flat=True):
        values = value if isinstance(value, list) else [value]
        used.update(str(item) for item in values if item is not None)
    return used


def response_count(field):
    return len(
        set(field.answers.values_list("application_id", flat=True))
        | set(
            ApplicationServiceSelection.objects.filter(option__field=field).values_list(
                "application_id", flat=True
            )
        )
    )


def application_form(
    festival, application=None, *, data=None, require_complete=False, schema_rows=None
):
    from .forms import TemplatePreviewForm
    from .schema import export_schema

    answers = {}
    if application is not None and application.pk:
        answers = {
            answer.field_id: answer.value for answer in application.answers.all()
        }
        selections = application.service_selections.all()
        if "service_selections" not in getattr(
            application, "_prefetched_objects_cache", {}
        ):
            selections = selections.select_related("option")
        else:
            selections = list(selections)
            prefetch_related_objects(selections, "option")
        for selection in selections:
            answers.setdefault(selection.option.field_id, []).append(
                str(selection.option_id)
            )
    form = TemplatePreviewForm(
        export_schema(
            festival,
            template=application.template
            if application and application.template_id
            else None,
        )
        if schema_rows is None
        else schema_rows,
        data=data,
        answers=answers,
        require_complete=require_complete,
        preview=False,
        timezone_name=festival.timezone,
    )
    if application is not None and application.pk:
        locks = {lock.field_id: lock for lock in application.fee_locks.all()}
        for entry in form.entries:
            lock = locks.get(entry["row"]["id"])
            if entry["kind"] == "datefee" and lock:
                entry["fee"] = {
                    "amount": lock.amount,
                    "kopecks": int(lock.amount * 100),
                    "display": [],
                    "locked": True,
                }
    return form


def saved_answer_errors(application, *, festival=None, schema_rows=None):
    festival = festival or application.festival
    saved = application_form(festival, application, schema_rows=schema_rows)
    checked = application_form(
        festival,
        application,
        data=saved.initial,
        require_complete=True,
        schema_rows=schema_rows,
    )
    return frozenset(
        (field, message)
        for field, errors in checked.errors.items()
        for message in errors
    )


def application_form_context(form, application=None):
    """Prepare displayed subtotals and saved hidden services for both interfaces."""
    from billing.calculator import calc_application_total, payment_balance
    from billing.presentation import balance_presentation, present_financial_totals

    at = form.evaluated_at if form is not None else None
    if (
        application is not None
        and application.pk
        and (application.was_submitted or application.status != "draft")
        and get_effective_status(application.festival, at=at) == "archived"
    ):
        if form is not None:
            form.entries = [
                entry
                for entry in form.entries
                if entry["kind"] not in ("service", "service1", "datefee")
            ]
        return {
            "financial_totals": present_financial_totals(
                calc_application_total(application, at=at)
            ),
            "show_balance": True,
        }
    hidden = []
    if application is not None and application.pk:
        if "service_selections" in getattr(
            application, "_prefetched_objects_cache", {}
        ):
            selections = list(application.service_selections.all())
            prefetch_related_objects(selections, "option__field")
            hidden = [item for item in selections if not item.option.field.is_active]
        else:
            hidden = list(
                application.service_selections.filter(
                    option__field__is_active=False
                ).select_related("option__field")
            )
    hidden_total = sum((item.option.price for item in hidden), Decimal("0.00"))
    total = hidden_total
    fee_total = Decimal("0.00")
    fee_items = []
    for entry in form.entries if form is not None else ():
        if entry["kind"] == "datefee" and "fee" in entry:
            fee_items.append(entry)
            total += entry["fee"]["amount"]
            fee_total += entry["fee"]["amount"]
        if entry["kind"] not in ("service", "service1"):
            continue
        values = entry["field"].value() or []
        if isinstance(values, str):
            values = [values]
        entry["cost_options"] = [
            {
                **option,
                "display_date": display_date(option.get("service_date")),
                "selected": str(option["id"]) in values,
            }
            for option in entry["row"]["services"]
            if not option.get("is_opt_out")
            and (option["is_active"] or str(option["id"]) in values)
        ]
        entry["has_cost_selection"] = any(
            option["selected"] for option in entry["cost_options"]
        )
        entry["subtotal"] = sum(
            (
                Decimal(option["price"])
                for option in entry["row"]["services"]
                if str(option["id"]) in values
            ),
            Decimal("0.00"),
        )
        total += entry["subtotal"]
    paid = application.paid_amount if application and application.pk else Decimal("0")
    due, overpaid = payment_balance(total, paid)
    return {
        "has_finance": bool(
            paid
            or hidden
            or any(
                entry["kind"] in ("service", "service1", "datefee")
                for entry in (form.entries if form else ())
            )
        ),
        "hidden_selections": hidden,
        "hidden_kopecks": int(hidden_total * 100),
        "service_total": total,
        "fee_total": fee_total,
        "fee_items": fee_items,
        "services_subtotal": total - fee_total,
        "balance_paid": paid,
        "balance_paid_kopecks": int(paid * 100),
        "balance_due": due,
        "balance_overpaid": overpaid,
        "balance": balance_presentation(due, overpaid),
        "financial_unavailable": bool(
            form is not None and any(entry.get("fee_error") for entry in form.entries)
        ),
        "show_balance": bool(
            application
            and application.pk
            and (application.was_submitted or application.status != "draft")
        ),
    }


def save_application_answers(application_id, *, actor, data, require_complete=False):
    try:
        _, form = _save_application(
            actor=actor,
            application_id=application_id,
            data=data,
            require_complete=require_complete,
        )
    except Application.DoesNotExist:
        raise PermissionDenied from None
    return form


def save_application(
    *,
    actor,
    data,
    festival_id=None,
    template_id=None,
    application_id=None,
    submit=False,
    revision=None,
    expected_updated_at=None,
    creation_id=None,
):
    return _save_application(
        actor=actor,
        data=data,
        festival_id=festival_id,
        template_id=template_id,
        application_id=application_id,
        require_complete=submit,
        submit=submit,
        revision=revision,
        expected_updated_at=expected_updated_at,
        edit_active=True,
        creation_id=creation_id,
    )


def _write_application_answers(application, form):
    """Write validated answers inside the caller's locked transaction."""
    from datetime import date, time

    answers = (
        {answer.field_id: answer for answer in application.answers.all()}
        if application.pk
        else {}
    )
    old_answers = {field_id: answer.value for field_id, answer in answers.items()}
    selections = (
        list(
            application.service_selections.values_list("option__field_id", "option_id")
        )
        if application.pk
        else []
    )
    old_services = {option_id for _, option_id in selections}
    services_by_field = {}
    for field_id, option_id in selections:
        services_by_field.setdefault(field_id, set()).add(option_id)
    new_answers = old_answers.copy()
    new_services = old_services.copy()
    selected_services = form.service_selections()
    create_answers, update_answers, delete_answers = [], [], []
    create_services, delete_services = set(), set()
    if application.pk is None:
        application.save()
    for entry in form.entries:
        if entry["kind"] in ("info", "datefee"):
            continue
        field_id = entry["row"]["id"]
        value = form.cleaned_data[entry["field"].name]
        if entry["kind"] in ("service", "service1"):
            selected = {int(option_id) for option_id in selected_services[entry["key"]]}
            before = services_by_field.get(field_id, set())
            delete_services.update(before - selected)
            create_services.update(selected - before)
            new_services.difference_update(before - selected)
            new_services.update(selected - before)
            continue
        if value is None or value == "" or value == []:
            if field_id in answers:
                delete_answers.append(field_id)
                new_answers.pop(field_id, None)
            continue
        if isinstance(value, (date, time)):
            value = value.isoformat()
        elif isinstance(value, Decimal):
            value = str(value)
        new_answers[field_id] = value
        answer = answers.get(field_id)
        if answer is None:
            create_answers.append(
                ApplicationAnswer(
                    application=application, field_id=field_id, value=value
                )
            )
        elif type(answer.value) is not type(value) or answer.value != value:
            answer.value = value
            update_answers.append(answer)
    if delete_answers:
        application.answers.filter(field_id__in=delete_answers).delete()
    if create_answers:
        ApplicationAnswer.objects.bulk_create(create_answers)
    if update_answers:
        ApplicationAnswer.objects.bulk_update(update_answers, ["value"])
    if delete_services:
        application.service_selections.filter(option_id__in=delete_services).delete()
    if create_services:
        ApplicationServiceSelection.objects.bulk_create(
            [
                ApplicationServiceSelection(
                    application=application, option_id=option_id
                )
                for option_id in create_services
            ]
        )
    return old_answers, new_answers, old_services, new_services


def _save_application(
    *,
    actor,
    data,
    festival_id=None,
    template_id=None,
    application_id=None,
    require_complete=False,
    submit=False,
    revision=None,
    edit_active=False,
    organizer=False,
    owner_id=None,
    expected_updated_at=None,
    restoring=False,
    creation_id=None,
):
    from .schema import export_schema, schema_revision

    if creation_id is not None:
        if application_id is not None:
            raise ValidationError(
                "Идентификатор создания применим только к новой анкете."
            )
        try:
            creation_id = UUID(str(creation_id))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError(
                "Некорректный идентификатор создания анкеты."
            ) from None

    if application_id is not None:
        if festival_id is not None or template_id is not None:
            raise ValidationError("Фестиваль сохранённой анкеты менять нельзя.")
        festival_id = (
            (Application.objects if organizer else Application.objects.for_owner(actor))
            .values_list("festival_id", flat=True)
            .get(pk=application_id)
        )
    elif festival_id is None:
        raise ValidationError("Выберите фестиваль.")
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        from notifications.models import NotificationEvent
        from notifications.services import candidate_ids, record_event

        recipient_ids = candidate_ids(festival)
        if organizer:
            owner_id = (
                Application.objects.values_list("owner_id", flat=True).get(
                    pk=application_id
                )
                if application_id
                else owner_id
            )
            locked_users = {
                user.pk: user
                for user in get_user_model()
                .objects.select_for_update()
                .filter(pk__in=[actor.pk, owner_id, *recipient_ids])
                .order_by("pk")
            }
            employee = locked_users.get(actor.pk)
            permission = "change" if application_id else "add"
            if (
                employee is None
                or not employee.is_active
                or not employee.is_staff
                or not employee.has_perm(f"applications.{permission}_application")
            ):
                raise PermissionDenied
            from festivals.access import require_management_locked, require_visibility

            require_management_locked(employee, festival)
            current = locked_users.get(owner_id)
            if current is None or not current.is_active:
                raise PermissionDenied("Аккаунт владельца недоступен.")
            if application_id is None:
                require_visibility(current, festival)
        else:
            locked_users = {
                user.pk: user
                for user in get_user_model()
                .objects.select_for_update()
                .filter(pk__in=[actor.pk, *recipient_ids])
                .order_by("pk")
            }
            current = locked_users.get(actor.pk)
            if current is not None and not current.is_active:
                current = None
            if current is not None:
                from festivals.access import require_visibility

                require_visibility(current, festival)
        template = None
        if application_id is None:
            templates = festival.application_templates.all()
            if template_id is None and templates.count() == 1:
                template = templates.first()
            elif template_id is not None:
                template = templates.filter(pk=template_id).first()
        if creation_id is not None and current is not None:
            # The festival lock serializes attempts from the same signed form.
            receipt = ApplicationCreation.objects.filter(pk=creation_id).first()
            if receipt is not None:
                if (
                    receipt.owner_id != current.pk
                    or receipt.festival_id != festival.pk
                    or (receipt.actor_id or receipt.owner_id) != actor.pk
                ):
                    raise PermissionDenied
                if receipt.application_id is None:
                    raise ValidationError(
                        "Созданная этой формой анкета уже удалена. Откройте новую форму."
                    )
                if not Application.objects.filter(
                    pk=receipt.application_id,
                    owner=current,
                    festival=festival,
                    template=template,
                ).exists():
                    raise PermissionDenied
                raise ApplicationAlreadyCreated(receipt.application_id)
        if application_id is None and template is None:
            raise ValidationError("Выберите шаблон этого фестиваля.")
        application = (
            Application.objects.select_for_update().get(
                pk=application_id, festival=festival
            )
            if application_id
            else Application(owner=current, festival=festival, template=template)
        )
        if (
            current is None
            or application.owner_id != current.pk
            or (
                organizer
                and application_id
                and application.status
                != (
                    Application.Status.WITHDRAWN
                    if restoring
                    else Application.Status.ACTIVE
                )
            )
            or (
                application.status != Application.Status.DRAFT
                and not (
                    edit_active
                    and application.status
                    == (
                        Application.Status.WITHDRAWN
                        if restoring and organizer
                        else Application.Status.ACTIVE
                    )
                    and (not submit or organizer)
                )
            )
        ):
            raise PermissionDenied
        allowed_states = ("open", "running") if organizer else ("open",)
        if restoring and (
            not organizer
            or not application_id
            or revision is None
            or expected_updated_at is None
        ):
            raise PermissionDenied(
                "Для восстановления требуется актуальное подтверждение."
            )
        if get_effective_status(festival) not in allowed_states:
            raise PermissionDenied("Приём анкет закрыт.")
        if expected_updated_at is not None and (
            application.updated_at.isoformat() != expected_updated_at
        ):
            raise ValidationError(
                "Анкета изменилась после открытия страницы. Проверьте актуальные данные перед повторным сохранением."
            )
        if not application.template.is_active and (
            not application_id
            or (submit and application.status == Application.Status.DRAFT)
        ):
            raise PermissionDenied(
                "Шаблон скрыт. Создание и отправка черновиков недоступны."
            )
        schema_rows = export_schema(festival, template=application.template)
        assert_form_ready(festival, rows=schema_rows)
        require_complete = (
            require_complete or application.status == Application.Status.ACTIVE
        )
        form = application_form(
            festival,
            application,
            data=data,
            require_complete=require_complete,
            schema_rows=schema_rows,
        )
        if revision is not None and revision != schema_revision(
            festival, rows=schema_rows
        ):
            form.is_valid()
            form.add_error(
                None,
                "Шаблон изменился. Проверьте актуальные вопросы и повторите сохранение.",
            )
            return application, form
        allowed = set(form.fields)
        if set(data) - allowed - {"csrfmiddlewaretoken"}:
            raise ValidationError("Переданы неизвестные поля анкеты.")
        if not form.is_valid():
            return application, form
        previous_status = application.status
        previous_submitted = application.was_submitted
        old_answers, new_answers, old_services, new_services = (
            _write_application_answers(application, form)
        )
        if submit:
            application.status = Application.Status.ACTIVE
            application.was_submitted = True
        application.save(update_fields=["status", "was_submitted", "updated_at"])
        event_type = None
        changes = []
        if restoring:
            event_type = NotificationEvent.Type.RESTORED
        elif previous_status == Application.Status.DRAFT and submit:
            event_type = (
                NotificationEvent.Type.REPEATED_SUBMISSION
                if previous_submitted
                else NotificationEvent.Type.FIRST_SUBMISSION
            )
        elif previous_status == Application.Status.ACTIVE:
            if old_answers != new_answers or old_services != new_services:
                event_type = NotificationEvent.Type.UPDATED
                for entry in form.entries:
                    if entry["kind"] in ("info", "datefee"):
                        continue
                    field_id = entry["row"]["id"]
                    if entry["kind"] in ("service", "service1"):
                        choices = entry["row"]["services"]
                        before = {
                            str(item["id"])
                            for item in choices
                            if item["id"] in old_services
                        }
                        after = {
                            str(item["id"])
                            for item in choices
                            if item["id"] in new_services
                        }
                        if before == after:
                            continue
                    elif old_answers.get(field_id) == new_answers.get(field_id):
                        continue
                    changes.append(
                        {
                            "field_id": field_id,
                            "field": entry["row"]["label"],
                        }
                    )
        if event_type:
            record_event(
                application,
                actor,
                event_type,
                [locked_users[pk] for pk in recipient_ids if pk in locked_users],
                changes=changes,
            )
        if creation_id is not None:
            ApplicationCreation.objects.create(
                key=creation_id,
                owner=current,
                actor=actor,
                festival=festival,
                application=application,
            )
        return application, form


def delete_application(application_id, *, actor):
    from festivals.services import synchronize_locked_festival

    festival_id = (
        Application.objects.for_owner(actor)
        .values_list("festival_id", flat=True)
        .get(pk=application_id)
    )
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        current = (
            get_user_model()
            .objects.select_for_update()
            .filter(pk=actor.pk, is_active=True)
            .first()
        )
        if current is None:
            raise PermissionDenied
        from festivals.access import require_visibility

        require_visibility(current, festival)
        synchronize_locked_festival(festival, at=moment())
        application = (
            Application.objects.select_for_update()
            .for_owner(current)
            .get(pk=application_id)
        )
        if application.status != Application.Status.DRAFT:
            raise PermissionDenied("Удалить можно только черновик.")
        application.delete()
        return get_effective_status(festival) == Festival.Status.ARCHIVED


def withdraw_application(
    application_id, *, actor, expected_updated_at=None, organizer=False
):
    festival_id = (
        (Application.objects if organizer else Application.objects.for_owner(actor))
        .values_list("festival_id", flat=True)
        .get(pk=application_id)
    )
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        from notifications.models import NotificationEvent
        from notifications.services import candidate_ids, record_event

        recipient_ids = candidate_ids(festival)
        locked_users = {
            user.pk: user
            for user in get_user_model()
            .objects.select_for_update()
            .filter(pk__in=[actor.pk, *recipient_ids])
            .order_by("pk")
        }
        current = locked_users.get(actor.pk)
        if current is not None and not current.is_active:
            current = None
        if current is None:
            raise PermissionDenied
        from festivals.access import require_management_locked, require_visibility

        if organizer:
            require_management_locked(current, festival)
        else:
            require_visibility(current, festival)
        if organizer and (
            not current.is_staff
            or not current.has_perm("applications.change_application")
        ):
            raise PermissionDenied
        application = (
            Application.objects.select_for_update()
            .filter(**({} if organizer else {"owner": current}))
            .get(pk=application_id)
        )
        if (
            get_effective_status(festival)
            not in (("open", "running") if organizer else ("open",))
            or application.status != Application.Status.ACTIVE
            or application.owner_id is None
        ):
            raise PermissionDenied(
                "Отозвать можно только активную анкету при открытом приёме."
            )
        if (
            expected_updated_at is not None
            and application.updated_at.isoformat() != expected_updated_at
        ):
            raise ValidationError(
                "Анкета изменилась. Проверьте сведения и подтвердите отзыв заново."
            )
        application.status = Application.Status.WITHDRAWN
        application.save(update_fields=["status", "updated_at"])
        record_event(
            application,
            current,
            NotificationEvent.Type.WITHDRAWN,
            [locked_users[pk] for pk in recipient_ids if pk in locked_users],
        )
        return application


def save_organizer_application(
    *,
    actor,
    data,
    festival_id=None,
    template_id=None,
    owner_id=None,
    application_id=None,
    revision=None,
    expected_updated_at=None,
    creation_id=None,
):
    return _save_application(
        actor=actor,
        data=data,
        festival_id=festival_id,
        template_id=template_id,
        owner_id=owner_id,
        application_id=application_id,
        revision=revision,
        expected_updated_at=expected_updated_at,
        creation_id=creation_id,
        organizer=True,
        require_complete=True,
        submit=True,
        edit_active=True,
    )


def restore_organizer_application(
    application_id, *, actor, data, revision, expected_updated_at
):
    return _save_application(
        actor=actor,
        data=data,
        application_id=application_id,
        revision=revision,
        expected_updated_at=expected_updated_at,
        organizer=True,
        restoring=True,
        edit_active=True,
        require_complete=True,
        submit=True,
    )


def require_schema_permission(actor, action, model="formfield"):
    current = get_user_model().objects.filter(pk=actor.pk, is_active=True).first()
    if current is None or not current.has_perm(f"applications.{action}_{model}"):
        raise PermissionDenied


def schema_errors(festival, *, rows=None, template=None):
    from .schema import export_schema, readiness

    return readiness(
        export_schema(festival, template=template) if rows is None else rows
    )


def can_submit_application(festival):
    return get_effective_status(festival) == Festival.Status.OPEN and bool(
        available_templates(festival)
    )


def available_templates(festival):
    return [
        template
        for template in festival.application_templates.all()
        if template.is_active and not schema_errors(festival, template=template)
    ]


def assert_form_ready(festival, *, rows=None):
    errors = schema_errors(festival, rows=rows)
    if errors:
        raise ValidationError(errors)
