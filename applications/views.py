from datetime import date
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from billing.calculator import calc_application_total, selected_services
from billing.presentation import present_financial_totals
from festivals.access import visible_festivals
from festivals.models import Festival
from festivals.services import get_effective_status

from .forms import TemplatePreviewForm, display_date, display_datetime
from .models import Application
from .schema import export_schema, schema_revision
from .services import (
    ApplicationAlreadyCreated,
    application_form,
    application_form_context,
    available_templates,
    can_submit_application,
    delete_application,
    save_application,
    saved_answer_errors,
    schema_errors,
    withdraw_application,
)


def application_return_url(request, fallback=None):
    fallback = fallback or reverse("accounts:home")
    target = request.GET.get("return_to") or request.POST.get("return_to", "")
    if not target and request.method == "GET":
        referrer = request.headers.get("Referer", "")
        if url_has_allowed_host_and_scheme(
            referrer,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            parts = urlsplit(referrer)
            target = parts.path + ("?" + parts.query if parts.query else "")
    if (
        not target.startswith("/")
        or len(target) > 2048
        or not url_has_allowed_host_and_scheme(target, allowed_hosts=set())
    ):
        return fallback
    try:
        path = urlsplit(target).path
        match = resolve(path)
    except (Resolver404, ValueError):
        return fallback
    if path == request.path or match.view_name not in {
        "home",
        "content_page",
        "accounts:home",
        "accounts:profile",
        "notifications:preferences",
        "applications:detail",
        "applications:edit",
    }:
        return fallback
    return target


def application_redirect(request, name, **kwargs):
    target = reverse(name, kwargs=kwargs)
    back_url = application_return_url(request)
    if back_url != reverse("accounts:home"):
        target += "?" + urlencode({"return_to": back_url})
    return redirect(target)


def available_festivals(user):
    return [
        festival
        for festival in visible_festivals(user)
        .filter(status__in=["open", "running"])
        .prefetch_related(
            "application_templates__form_fields__options",
            "application_templates__form_fields__service_options",
            "application_templates__form_fields__fee_periods",
        )
        .order_by("start_date", "pk")
        if can_submit_application(festival)
    ]


def displayed_financial_totals(application, *, schema_rows=None):
    if application.festival.status == Festival.Status.DRAFT:
        form = application_form(
            application.festival, application, schema_rows=schema_rows
        )
        if any(entry.get("fee_error") for entry in form.entries):
            services, _ = selected_services(application)
            for service in services:
                if service["service_date"]:
                    service["service_date"] = date.fromisoformat(
                        service["service_date"]
                    )
            return {
                "unavailable": True,
                "paid": application.paid_amount,
                "services": services,
            }
    return present_financial_totals(calc_application_total(application))


def application_context(application, *, schema_rows=None):
    festival = application.festival
    state = get_effective_status(festival)
    status = application.status
    if state == Festival.Status.ARCHIVED and status == Application.Status.ACTIVE:
        status = Application.Status.ARCHIVED
    archived = status in (Application.Status.ARCHIVED, Application.Status.WITHDRAWN)
    draft = status == Application.Status.DRAFT
    reason = {
        "draft": "Приём анкет сейчас закрыт.",
        "running": "Фестиваль уже начался. Анкета доступна для просмотра. По вопросам участия и изменения данных обратитесь к организаторам.",
        "archived": "Фестиваль завершился. Сохранённый черновик доступен для просмотра и удаления."
        if draft
        else "Фестиваль завершился, анкета перенесена в архив. Здесь сохранены ваши ответы и выбранные услуги.",
    }.get(state, "")
    if status == Application.Status.WITHDRAWN:
        reason = "Участие по этой анкете отменено. Ответы и выбранные услуги сохранены в архиве."
        if state in ("open", "running"):
            reason += " Для восстановления участия обратитесь к организаторам."
    editable = draft or application.status == Application.Status.ACTIVE
    if (
        state == "open"
        and editable
        and schema_errors(festival, rows=schema_rows, template=application.template)
    ):
        reason = "Форма фестиваля временно недоступна для заполнения."
    return {
        "application": application,
        "festival": festival,
        "is_draft": draft,
        "archived": archived,
        "status_label": Application.Status(status).label,
        "can_edit": editable and state == "open" and not reason,
        "can_submit_draft": application.template.is_active,
        "can_withdraw": status == Application.Status.ACTIVE and state == "open",
        "closed_reason": reason,
    }


def dashboard_context(user, params):
    tab = params.get("tab", "all")
    if tab not in ("all", "drafts", "submitted", "archive"):
        tab = "all"
    festivals = {
        festival.pk: festival
        for festival in visible_festivals(user)
        .filter(applications__owner=user)
        .distinct()
        .prefetch_related(
            "application_templates__form_fields__options",
            "application_templates__form_fields__service_options",
            "application_templates__form_fields__fee_periods",
        )
    }
    archived_ids = [
        pk
        for pk, festival in festivals.items()
        if get_effective_status(festival) == "archived"
    ]
    query = Application.objects.for_owner(user).filter(
        festival__in=visible_festivals(user)
    )
    archive_filter = Q(status__in=["archived", "withdrawn"]) | Q(
        status="active", festival_id__in=archived_ids
    )
    submitted_filter = Q(status="active") & ~Q(festival_id__in=archived_ids)
    counts = query.aggregate(
        all=Count("pk"),
        drafts=Count("pk", filter=Q(status="draft")),
        submitted=Count("pk", filter=submitted_filter),
        archive=Count("pk", filter=archive_filter),
    )
    if tab == "archive":
        query = query.filter(archive_filter)
    elif tab != "all":
        query = (
            query.filter(status="draft")
            if tab == "drafts"
            else query.filter(submitted_filter)
        )
    query = query.prefetch_related(
        "answers__field", "service_selections__option__field", "fee_locks__field"
    )
    page = Paginator(query, 20).get_page(params.get("page"))
    cards = []
    schemas = {}
    templates = {
        template.pk: template
        for festival in festivals.values()
        for template in festival.application_templates.all()
    }

    def rows_for(application):
        if application.template_id not in schemas:
            schemas[application.template_id] = export_schema(
                application.festival, template=application.template
            )
        return schemas[application.template_id]

    for application in page:
        application.festival = festivals[application.festival_id]
        application.template = templates[application.template_id]
        festival = application.festival
        rows = (
            rows_for(application)
            if get_effective_status(festival) == Festival.Status.OPEN
            and application.status
            in (Application.Status.DRAFT, Application.Status.ACTIVE)
            else None
        )
        card = application_context(application, schema_rows=rows)
        card["draft_total"] = None
        if application.was_submitted or application.status != "draft":
            card["financial_totals"] = displayed_financial_totals(
                application,
                schema_rows=rows_for(application)
                if festival.status == Festival.Status.DRAFT
                else rows,
            )
        else:
            draft_form = application_form(
                festival, application, schema_rows=rows_for(application)
            )
            if not any(entry.get("fee_error") for entry in draft_form.entries):
                card["draft_total"] = application_form_context(draft_form, application)[
                    "service_total"
                ]
        card["needs_attention"] = False
        if application.status == "active" and not card["archived"]:
            card["needs_attention"] = bool(
                saved_answer_errors(
                    application, festival=festival, schema_rows=rows_for(application)
                )
            )
            if card["needs_attention"]:
                card["attention_message"] = (
                    "Форма анкеты изменилась. Дополните или исправьте ответы."
                    if card["can_edit"]
                    else "Форма анкеты изменилась. Для дополнения ответов обратитесь к организаторам."
                )
        cards.append(card)
    return {"tab": tab, "page_obj": page, "cards": cards, "application_counts": counts}


def own_application(user, pk):
    return get_object_or_404(
        Application.objects.for_owner(user)
        .filter(festival__in=visible_festivals(user))
        .select_related("festival", "template"),
        pk=pk,
    )


def submitted_answer_text(data, snapshot):
    rows = (
        {
            f"field_{row['id']}": row
            for row in snapshot["rows"]
            if row["field_type"] not in ("info", "datefee")
        }
        if snapshot
        else {}
    )
    names = [
        *rows,
        *(
            name
            for name in data
            if name.startswith("field_") and name[6:].isdecimal() and name not in rows
        ),
    ]
    answers = []
    for name in names:
        row = rows.get(name, {})
        values = data.getlist(name)
        if row.get("field_type") == "boolean":
            values = ["Да" if values else "Нет"]
        elif row.get("field_type") in ("single", "multi", "service", "service1"):
            choices = {
                str(option["id"]): option["label"]
                + (
                    f" — {display_date(option['service_date'])}"
                    if option.get("service_date")
                    else ""
                )
                for option in [*row["options"], *row["services"]]
            }
            values = [choices.get(value, value) for value in values]
        answers.append(
            f"{row.get('label', name)}\n" + ("\n".join(values) or "Не заполнено")
        )
    return "\n\n".join(answers)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def edit_application(request, pk=None):
    application = own_application(request.user, pk) if pk else None
    festivals = [] if application else available_festivals(request.user)
    festival = application.festival if application else None
    snapshot = None
    recovery_snapshot = None
    snapshot_token = request.POST.get("form_snapshot", "")
    if request.method == "POST":
        try:
            expired = False
            try:
                candidate = signing.loads(
                    snapshot_token,
                    salt="applications.form",
                    max_age=3600 if pk is None else None,
                )
            except signing.SignatureExpired:
                # Expired snapshots may label input, but never authorize saving.
                candidate = signing.loads(snapshot_token, salt="applications.form")
                expired = True
            if (
                candidate["actor"] == request.user.pk
                and str(candidate["festival"]) == request.POST.get("festival")
                and candidate.get("application") == pk
                and (pk is None or isinstance(candidate.get("updated_at"), str))
            ):
                recovery_snapshot = candidate
                if not expired:
                    snapshot = candidate
        except (signing.BadSignature, KeyError, TypeError):
            pass
    if festival is None:
        selected = (
            request.POST.get("festival")
            if request.method == "POST"
            else request.GET.get("festival")
        )
        if not selected and len(festivals) == 1:
            selected = str(festivals[0].pk)
        festival = next((item for item in festivals if str(item.pk) == selected), None)
        if (
            festival is None
            and request.method == "POST"
            and selected
            and selected.isdecimal()
        ):
            festival = (
                visible_festivals(request.user)
                .filter(pk=int(selected), status__in=["open", "running", "archived"])
                .first()
            )
            if snapshot is not None:
                festival = (
                    visible_festivals(request.user).filter(pk=int(selected)).first()
                )
    context = {
        "account_tab": "applications",
        "back_url": application_return_url(request),
        "application": application,
        "festivals": festivals,
        "festival": festival,
    }
    if festival is None:
        if request.method == "POST":
            context["error"] = (
                "Выбранный фестиваль недоступен. Выберите фестиваль с открытым приёмом."
            )
            context["recovery_text"] = submitted_answer_text(
                request.POST, recovery_snapshot
            )
        return render(
            request,
            "applications/edit.html",
            context,
            status=409 if request.method == "POST" else 200,
        )
    templates = [] if application else available_templates(festival)
    params = request.POST if request.method == "POST" else request.GET
    selected_template = params.get("template")
    template = (
        application.template
        if application
        else next(
            (item for item in templates if str(item.pk) == selected_template), None
        )
    )
    if (
        template is None
        and len(templates) == 1
        and (request.method == "GET" or not selected_template)
    ):
        template = templates[0]
    context.update(templates=templates, selected_template=template)
    if template is None:
        if request.method == "POST":
            context["error"] = "Шаблон недоступен для создания анкеты."
            context["recovery_text"] = submitted_answer_text(
                request.POST, recovery_snapshot
            )
        return render(
            request,
            "applications/edit.html",
            context,
            status=409 if request.method == "POST" else 200,
        )
    request_rows = (
        export_schema(festival, template=template) if request.method == "GET" else None
    )
    state = (
        application_context(application, schema_rows=request_rows)
        if application
        else {"can_edit": True}
    )
    if application:
        context.update(state)
    if request.method == "GET" and application and not state["can_edit"]:
        return application_redirect(request, "applications:detail", pk=pk)
    form = (
        application_form(
            festival,
            application or Application(festival=festival, template=template),
            schema_rows=request_rows,
        )
        if request.method == "GET"
        else None
    )
    status = 200
    if request.method == "GET" and application and application.status == "active":
        checked = application_form(
            festival,
            application,
            data=form.initial,
            require_complete=True,
            schema_rows=request_rows,
        )
        if not checked.is_valid():
            form = checked
    if request.method == "POST":
        data = request.POST.copy()
        action = data.pop("action", [""])[0]
        revision = data.pop("schema_revision", [""])[0]
        data.pop("form_snapshot", None)
        data.pop("return_to", None)
        posted_template = data.pop("template", [str(template.pk)])[0]
        posted_festival = data.pop("festival", [str(festival.pk)])[0]
        try:
            allowed_actions = (
                {"update"}
                if application and application.status == "active"
                else {"draft", "submit"}
            )
            if (
                action not in allowed_actions
                or posted_festival != str(festival.pk)
                or posted_template != str(template.pk)
            ):
                raise ValidationError("Недопустимое действие или фестиваль.")
            if (
                snapshot is None
                or snapshot.get("template") != template.pk
                or (pk is None and not snapshot.get("creation_id"))
            ):
                raise ValidationError(
                    "Версию формы не удалось подтвердить. Откройте актуальную форму в новой вкладке и перенесите нужные изменения."
                )
            if revision != snapshot["revision"]:
                raise ValidationError(
                    "Версия вопросов не соответствует открытой форме. Откройте актуальную форму в новой вкладке и перенесите нужные ответы."
                )
            application, form = save_application(
                actor=request.user,
                data=data,
                application_id=pk,
                festival_id=None if pk else festival.pk,
                template_id=None if pk else template.pk,
                submit=action == "submit",
                revision=revision,
                expected_updated_at=snapshot["updated_at"] if pk is not None else None,
                creation_id=snapshot["creation_id"] if pk is None else None,
            )
            if form.is_valid():
                messages.success(
                    request,
                    "Изменения анкеты сохранены."
                    if action == "update"
                    else "Анкета отправлена. Участие зарегистрировано."
                    if action == "submit"
                    else "Черновик сохранён.",
                )
                if action == "submit":
                    return redirect("accounts:home")
                return application_redirect(
                    request, "applications:edit", pk=application.pk
                )
            if form.non_field_errors():
                status = 409
        except ApplicationAlreadyCreated as result:
            messages.info(
                request, "Эта форма уже сохранена. Открыта созданная ранее анкета."
            )
            return application_redirect(
                request, "applications:edit", pk=result.application_id
            )
        except (PermissionDenied, ValidationError) as error:
            form = (
                TemplatePreviewForm(
                    snapshot["rows"],
                    data=data,
                    preview=False,
                    require_complete=False,
                    timezone_name=festival.timezone,
                )
                if snapshot is not None and get_effective_status(festival) != "open"
                else application_form(
                    festival,
                    application or Application(festival=festival, template=template),
                    data=data,
                )
            )
            form.is_valid()
            form.add_error(
                None,
                " ".join(error.messages)
                if isinstance(error, ValidationError)
                else str(error) or "Действие больше недоступно.",
            )
            status = 409
        except (Application.DoesNotExist, Festival.DoesNotExist):
            raise Http404 from None
    context.update(application_form_context(form, application))
    context["answer_errors"] = [
        entry for entry in form.entries if entry.get("field") and entry["field"].errors
    ]
    context.update(form=form, preview_form=form)
    if status == 409:
        context["recovery_text"] = submitted_answer_text(
            request.POST, recovery_snapshot
        )
    displayed_revision = (
        snapshot["revision"]
        if request.method == "POST" and snapshot is not None
        else schema_revision(festival, rows=request_rows, template=template)
    )
    context["schema_revision"] = displayed_revision
    if request.method == "POST":
        # Keep the submitted version tied to the rejected input, even on retry.
        context["form_snapshot"] = snapshot_token if snapshot is not None else ""
    else:
        context["form_snapshot"] = signing.dumps(
            {
                "actor": request.user.pk,
                "festival": festival.pk,
                "template": template.pk,
                "application": pk,
                "creation_id": str(uuid4()) if pk is None else None,
                "updated_at": application.updated_at.isoformat() if pk else None,
                "rows": [entry["row"] for entry in form.entries],
                "revision": displayed_revision,
            },
            salt="applications.form",
            compress=True,
        )
    return render(request, "applications/edit.html", context, status=status)


@never_cache
@login_required
@require_http_methods(["GET"])
def detail(request, pk):
    application = own_application(request.user, pk)
    rows = export_schema(application.festival, template=application.template)
    context = {
        "account_tab": "applications",
        "back_url": application_return_url(request),
        **application_context(application, schema_rows=rows),
    }
    answers = {answer.field_id: answer.value for answer in application.answers.all()}
    entries = []
    for row in rows:
        if not row["is_active"] or row["field_type"] in (
            "info",
            "service",
            "service1",
            "datefee",
        ):
            continue
        value = answers.get(row["id"])
        if row["field_type"] in ("single", "multi"):
            values = value if isinstance(value, list) else [value]
            labels = {
                str(option["id"]): option["label"]
                + (" — больше недоступен" if not option["is_active"] else "")
                for option in row["options"]
            }
            value = ", ".join(
                labels.get(str(item), "Вариант недоступен")
                for item in values
                if item is not None
            )
        elif row["field_type"] == "boolean" and value is not None:
            value = "Да" if value else "Нет"
        elif row["field_type"] == "time" and value:
            value = value[:5]
        elif row["field_type"] == "datetime" and value:
            value = display_datetime(value)
        elif row["field_type"] == "day" and value:
            value = display_date(value)
        entries.append(
            {
                "label": row["label"],
                "value": value if value not in (None, "") else "Не заполнено",
            }
        )
    fee_entries = (
        []
        if get_effective_status(application.festival) == "archived"
        else [
            entry
            for entry in application_form(
                application.festival, application, schema_rows=rows
            ).entries
            if entry["kind"] == "datefee"
        ]
    )
    totals = displayed_financial_totals(application, schema_rows=rows)
    context.update(
        entries=entries,
        fee_entries=fee_entries,
        selections=application.service_selections.select_related("option__field"),
        totals=totals,
        financial_totals=totals,
        show_balance=application.was_submitted or application.status != "draft",
    )
    return render(request, "applications/detail.html", context)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def delete(request, pk):
    application = own_application(request.user, pk)
    context = {"account_tab": "applications", **application_context(application)}
    if not context["is_draft"]:
        raise PermissionDenied("Удалить можно только черновик.")
    if request.method == "POST":
        try:
            delete_application(pk, actor=request.user)
        except (Application.DoesNotExist, Festival.DoesNotExist):
            raise Http404 from None
        except PermissionDenied as error:
            context["error"] = str(error)
            return render(request, "applications/delete.html", context, status=409)
        messages.success(request, "Анкета удалена.")
        return redirect("/account/?tab=drafts")
    return render(request, "applications/delete.html", context)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def withdraw(request, pk):
    application = own_application(request.user, pk)
    context = {
        "account_tab": "applications",
        "back_url": application_return_url(
            request, fallback=reverse("applications:detail", kwargs={"pk": pk})
        ),
        **application_context(application),
    }
    if not context["can_withdraw"]:
        raise PermissionDenied(
            "Отозвать можно только активную анкету при открытом приёме."
        )
    if request.method == "POST":
        try:
            token = signing.loads(
                request.POST.get("confirmation", ""),
                salt="applications.withdraw",
                max_age=3600,
            )
            if token["actor"] != request.user.pk or token["application"] != pk:
                raise signing.BadSignature
            withdraw_application(
                pk, actor=request.user, expected_updated_at=token["updated_at"]
            )
        except (Application.DoesNotExist, Festival.DoesNotExist):
            raise Http404 from None
        except (signing.BadSignature, KeyError, TypeError, ValidationError):
            context["error"] = (
                "Анкета или подтверждение изменились. Проверьте сведения и подтвердите отзыв заново."
            )
        except PermissionDenied as error:
            context["error"] = str(error)
        else:
            messages.success(request, "Анкета отозвана и перенесена в архив.")
            return redirect("applications:detail", pk=pk)
    application.refresh_from_db()
    context["confirmation"] = signing.dumps(
        {
            "actor": request.user.pk,
            "application": pk,
            "updated_at": application.updated_at.isoformat(),
        },
        salt="applications.withdraw",
    )
    return render(
        request,
        "applications/withdraw.html",
        context,
        status=409 if context.get("error") else 200,
    )
