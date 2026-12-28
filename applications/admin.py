from itertools import chain
from uuid import UUID, uuid4

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import AdminForm
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import (
    PermissionDenied,
    SuspiciousOperation,
    ValidationError,
)
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    BooleanField,
    Case,
    Exists,
    F,
    Func,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    TextField,
    When,
)
from django.http import Http404, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.formats import number_format
from django.utils.html import format_html, format_html_join
from django.utils.text import Truncator, smart_split, unescape_string_literal
from unfold.admin import ModelAdmin
from unfold.contrib.filters.admin import DropdownFilter
from unfold.forms import BaseDialogForm
from unfold.widgets import (
    UnfoldAdminSelect2Widget,
    UnfoldAdminSelectWidget,
    UnfoldAdminTextInputWidget,
)

from billing.admin_fees import FeeLockAdminMixin
from billing.calculator import calc_application_total
from billing.forms import PaymentForm, financial_form_errors
from billing.models import AuditEvent, FeeLock, PaymentOperation
from billing.presentation import balance_presentation
from billing.registry import (
    SnapshotFeeLocked,
    SnapshotServiceSelected,
    annotate_registry,
)
from billing.services import change_paid_amount, payment_allowed
from festivals.access import managed_festivals
from festivals.models import Festival
from festivals.services import get_effective_status

from .admin_versions import (
    advance_financial_answer_version,
    read_financial_answer_version,
)
from .answer_table import prepare_answer_table
from .export import FIXED_COLUMNS, export_filename, export_xlsx
from .models import (
    Application,
    ApplicationAnswer,
    ApplicationServiceSelection,
    FormField,
    ServiceOption,
)
from .schema import schema_revision
from .services import (
    ApplicationAlreadyCreated,
    application_form,
    application_form_context,
    restore_organizer_application,
    save_organizer_application,
    withdraw_application,
)


class WithdrawalDialogForm(BaseDialogForm):
    form_before_template = "admin/applications/withdraw_dialog_details.html"

    def get_before_template_context(self, request, object_id):
        return {
            "notice": getattr(self, "notice", ""),
            "subject": getattr(self, "subject", ""),
        }


def answer_option_filters(columns, selections):
    """Build answer and service filter choices for the selected festival."""
    filters = []
    service_filters = []
    for field in columns:
        if field.field_type not in ("single", "multi", "service", "service1"):
            continue
        options = (
            field.service_options.all()
            if field.field_type in ("service", "service1")
            else field.options.all()
        )
        target_filters = (
            service_filters if field.field_type in ("service", "service1") else filters
        )
        target_filters.append(
            {
                "label": field.label,
                "name": f"answer_{field.pk}",
                "options": [
                    {
                        "value": option.pk,
                        "label": option.label,
                        "checked": str(option.pk) in selections.get(field.pk, set()),
                        "hidden": not option.is_active,
                    }
                    for option in options
                ],
            }
        )
    return filters, service_filters


def ordered_festivals(user):
    rank = {"open": 0, "running": 1, "draft": 2, "archived": 3}
    return sorted(
        managed_festivals(user, apply_preference=True),
        key=lambda f: (
            rank[get_effective_status(f)],
            str(f.start_date or "9999"),
            f.pk,
        ),
    )


def selectable_festivals(user):
    festivals = ordered_festivals(user)
    draft_ids = {
        festival.pk
        for festival in festivals
        if get_effective_status(festival) == Festival.Status.DRAFT
    }
    with_history = set(
        Application.objects.filter(festival_id__in=draft_ids)
        .exclude(status=Application.Status.DRAFT)
        .order_by()
        .values_list("festival_id", flat=True)
        .distinct()
    )
    return [
        festival
        for festival in festivals
        if (festival.pk not in draft_ids or festival.pk in with_history)
        and (
            not user.hide_archived_festivals
            or get_effective_status(festival) != Festival.Status.ARCHIVED
        )
    ]


class AnswerText(Func):
    output_field = TextField()

    def as_sql(self, compiler, connection, **extra_context):
        source, params = compiler.compile(self.source_expressions[0])
        if connection.vendor == "postgresql":
            return f"({source} #>> '{{}}')", params
        if connection.vendor == "sqlite":
            return f"json_extract({source}, '$')", params
        raise NotImplementedError("Поиск ответов поддерживает PostgreSQL и SQLite.")


class FestivalFilter(DropdownFilter):
    title = "Фестиваль"
    parameter_name = "festival__id__exact"
    all_option = ["", "Фестивали — все"]

    def lookups(self, request, model_admin):
        return [
            (f.pk, f"{f.name} — {Festival.Status(get_effective_status(f)).label}")
            for f in selectable_festivals(request.user)
        ]

    def queryset(self, request, queryset):
        return queryset.filter(festival_id=self.value()) if self.value() else queryset


def registry_template(request):
    if hasattr(request, "_registry_template"):
        return request._registry_template
    festivals = selectable_festivals(request.user)
    festival_id = request.GET.get("festival__id__exact", "")
    festival = next((item for item in festivals if str(item.pk) == festival_id), None)
    if not festival_id:
        with_templates = [
            item for item in festivals if item.application_templates.exists()
        ]
        if len(with_templates) == 1:
            festival = with_templates[0]
    template_id = request.GET.get("application_template", "")
    templates = list(festival.application_templates.all()) if festival else []
    template = next((item for item in templates if str(item.pk) == template_id), None)
    if len(templates) == 1 and not template_id:
        template = templates[0]
    request._registry_templates = templates
    request._registry_template = template
    return template


class ApplicationTemplateFilter(DropdownFilter):
    title = "Шаблон анкеты"
    parameter_name = "application_template"
    all_option = ["", "Выберите шаблон"]

    def lookups(self, request, model_admin):
        registry_template(request)
        return [(item.pk, item.name) for item in request._registry_templates]

    def queryset(self, request, queryset):
        return queryset


class ApplicationStateFilter(admin.SimpleListFilter):
    title = "Статус анкеты"
    parameter_name = "application_status"

    def lookups(self, request, model_admin):
        return [
            (value, label)
            for value, label in Application.Status.choices
            if value != "draft"
        ]

    def queryset(self, request, queryset):
        ended = [
            f.pk
            for f in ordered_festivals(request.user)
            if get_effective_status(f) == "archived"
        ]
        if self.value() == "archived":
            return queryset.filter(
                Q(status="archived") | Q(status="active", festival_id__in=ended)
            )
        if self.value() == "active":
            return queryset.filter(status="active").exclude(festival_id__in=ended)
        if self.value() == "withdrawn":
            return queryset.filter(status="withdrawn")
        return queryset


class BalanceFilter(admin.SimpleListFilter):
    title = "Баланс"
    parameter_name = "balance"
    labels = (
        ("due", "Есть долг"),
        ("overpaid", "Есть переплата"),
        ("settled", "Полный расчёт"),
    )

    def lookups(self, request, model_admin):
        return self.labels

    def queryset(self, request, queryset):
        if self.value() == "due":
            return queryset.filter(registry_due__gt=0)
        if self.value() == "overpaid":
            return queryset.filter(registry_overpaid__gt=0)
        if self.value() == "settled":
            return queryset.filter(registry_due=0, registry_overpaid=0)
        return queryset


class ServiceFilter(admin.SimpleListFilter):
    title = "Услуги"
    parameter_name = "service"
    template = "admin/applications/grouped_filter.html"

    def lookups(self, request, model_admin):
        selected = request.GET.get("festival__id__exact", "")
        if (
            not selected.isdecimal()
            or not managed_festivals(request.user).filter(pk=selected).exists()
        ):
            return []
        options = (
            ServiceOption.objects.filter(field__template=registry_template(request))
            .select_related("field")
            .order_by("field__order", "order", "pk")
        )
        self.groups = []
        selected_values = set(request.GET.getlist(self.parameter_name))
        for option in options:
            if not self.groups or self.groups[-1]["id"] != option.field_id:
                self.groups.append(
                    {"id": option.field_id, "label": option.field.label, "options": []}
                )
            self.groups[-1]["options"].append(
                {
                    "value": str(option.pk),
                    "label": option.label,
                    "checked": str(option.pk) in selected_values,
                }
            )
        return [(option.pk, option.label) for option in options]

    def queryset(self, request, queryset):
        selected = request.GET.get("festival__id__exact", "")
        values = set(request.GET.getlist(self.parameter_name)) - {""}
        if selected.isdecimal() and values:
            if any(not value.isdecimal() for value in values):
                return queryset.none()
            options = list(
                ServiceOption.objects.filter(
                    pk__in=values, field__festival_id=int(selected)
                )
            )
            if len(options) != len(values):
                return queryset.none()
            archived = [
                f.pk
                for f in ordered_festivals(request.user)
                if get_effective_status(f) == "archived"
            ]
            snapshot = Q(
                festival_id__in=archived,
                financial_snapshot_current=True,
                financial_snapshot__isnull=False,
            )
            groups = {}
            for option in options:
                name = f"registry_service_{option.pk}"
                queryset = queryset.annotate(
                    **{
                        name: Case(
                            When(snapshot, then=SnapshotServiceSelected(option.pk)),
                            default=Exists(
                                ApplicationServiceSelection.objects.filter(
                                    application_id=OuterRef("pk"), option_id=option.pk
                                )
                            ),
                            output_field=BooleanField(),
                        )
                    }
                )
                groups[option.field_id] = groups.get(option.field_id, Q()) | Q(
                    **{name: True}
                )
            for condition in groups.values():
                queryset = queryset.filter(condition)
            return queryset
        return queryset


class FeeStatusFilter(admin.SimpleListFilter):
    title = "Платы по дате"
    parameter_name = "fee_status"
    template = "admin/applications/grouped_filter.html"

    def lookups(self, request, model_admin):
        selected = request.GET.get("festival__id__exact", "")
        if (
            not selected.isdecimal()
            or not managed_festivals(request.user).filter(pk=selected).exists()
        ):
            return []
        fields = FormField.objects.filter(
            template=registry_template(request), field_type="datefee", is_active=True
        )
        selected_values = set(request.GET.getlist(self.parameter_name))
        self.groups = [
            {
                "id": field.pk,
                "label": field.label,
                "options": [
                    {
                        "value": f"{field.pk}:{state}",
                        "label": label.capitalize(),
                        "checked": f"{field.pk}:{state}" in selected_values,
                    }
                    for state, label in (
                        ("yes", "зафиксирован"),
                        ("no", "не зафиксирован"),
                    )
                ],
            }
            for field in fields
        ]
        return [
            (f"{field.pk}:{state}", f"{field.label}: {label}")
            for field in fields
            for state, label in (("yes", "зафиксирован"), ("no", "не зафиксирован"))
        ]

    def queryset(self, request, queryset):
        values = set(request.GET.getlist(self.parameter_name)) - {""}
        if not values <= {str(value) for value, _ in self.lookup_choices}:
            return queryset.none()
        for value in values:
            if value.endswith(":yes") and value[:-4] + ":no" in values:
                continue
            if value.endswith(":no") and value[:-3] + ":yes" in values:
                continue
            queryset = self.filter_value(request, queryset, value)
        return queryset

    def filter_value(self, request, queryset, value):
        parts = value.split(":")
        selected = request.GET.get("festival__id__exact", "")
        if (
            len(parts) != 2
            or not parts[0].isdecimal()
            or parts[1] not in ("yes", "no")
            or not selected.isdecimal()
        ):
            return queryset
        field_id = int(parts[0])
        if not FormField.objects.filter(
            pk=field_id,
            template=registry_template(request),
            field_type="datefee",
            is_active=True,
        ).exists():
            return queryset.none()
        archived = [
            f.pk
            for f in ordered_festivals(request.user)
            if get_effective_status(f) == "archived"
        ]
        snapshot = Q(
            festival_id__in=archived,
            financial_snapshot_current=True,
            financial_snapshot__isnull=False,
        )
        return queryset.annotate(
            registry_fee_locked=Case(
                When(snapshot, then=SnapshotFeeLocked(field_id)),
                default=Exists(
                    FeeLock.objects.filter(
                        application_id=OuterRef("pk"), field_id=field_id
                    )
                ),
                output_field=BooleanField(),
            )
        ).filter(registry_fee_locked=parts[1] == "yes")


@admin.register(Application)
class ApplicationAdmin(FeeLockAdminMixin, ModelAdmin):
    list_display = (
        "festival",
        "owner_label",
        "participant_label",
        "fees_display",
        "total_display",
        "paid_display",
        "balance_display",
        "modified_display",
    )
    list_display_links = ("participant_label",)
    list_filter = (
        FestivalFilter,
        ApplicationTemplateFilter,
        ApplicationStateFilter,
        BalanceFilter,
        FeeStatusFilter,
        ServiceFilter,
    )
    list_filter_options = {
        "festival__id__exact": {"horizontal": True},
        "application_template": {"horizontal": True},
    }
    list_filter_submit = True
    search_fields = ("owner__email", "owner__first_name", "owner__last_name")
    ordering = ("status", "-updated_at", "-pk")
    list_per_page = 25
    list_max_show_all = 0
    show_full_result_count = False
    actions = None
    warn_unsaved_form = False

    def get_urls(self):
        return [
            path(
                "answers/",
                self.admin_site.admin_view(self.answers_view),
                name="applications_application_answers",
            ),
            *super().get_urls(),
        ]

    def export_changelist(self, request):
        mode = request.GET.get("export", "")
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        if mode not in ("all", "filtered"):
            raise SuspiciousOperation("Неизвестный режим выгрузки.")
        original = request.GET
        params = original.copy()
        params.pop("export", None)
        if mode == "all":
            festival = params.get("festival__id__exact", "")
            template_id = params.get("application_template")
            params.clear()
            if template_id:
                params["application_template"] = template_id
            if festival:
                params["festival__id__exact"] = festival
        request.GET = params
        try:
            changelist = self.get_changelist_instance(request)
            applications = changelist.queryset
        finally:
            request.GET = original
        if not applications.exists():
            messages.warning(request, "Нет анкет для выгрузки.")
            query = original.copy()
            query.pop("export", None)
            return redirect(f"{request.path}?{query.urlencode()}")
        template = registry_template(request)
        return export_xlsx(
            ({"application": app} for app in applications.iterator(chunk_size=200)),
            [],
            {key for key, _ in FIXED_COLUMNS},
            self,
            registry=True,
            filename=export_filename(
                "Анкеты",
                mode,
                festival=template.festival if template else None,
                template=template,
            ),
        )

    def answers_view(self, request):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        export_mode = request.GET.get("export", "")
        if export_mode and export_mode not in ("all", "filtered"):
            raise SuspiciousOperation("Неизвестный режим выгрузки.")
        festivals = selectable_festivals(request.user)
        selected = request.GET.get("festival", "")
        if selected and not selected.isdecimal():
            raise SuspiciousOperation("Неизвестный фестиваль.")
        festival = (
            get_object_or_404(managed_festivals(request.user), pk=int(selected))
            if selected.isdecimal()
            else None
        )
        templates = list(festival.application_templates.all()) if festival else []
        selected_template = request.GET.get("template", "")
        template = next(
            (item for item in templates if str(item.pk) == selected_template), None
        )
        if len(templates) == 1 and not selected_template:
            template = templates[0]
        template_widget = UnfoldAdminSelect2Widget(
            attrs={
                "id": "answer-template",
                "data-submit": True,
                "aria-label": "Шаблон анкеты",
            },
            choices=[("", "Выберите шаблон")]
            + [(item.pk, item.name) for item in templates],
        )
        festival_widget = UnfoldAdminSelect2Widget(
            attrs={"id": "festival", "data-submit": True},
            choices=[("", "Выберите фестиваль")]
            + [
                (
                    item.pk,
                    f"{item.name} — {Festival.Status(get_effective_status(item)).label}",
                )
                for item in festivals
            ],
        )
        params = request.GET
        if export_mode == "all":
            params = request.GET.copy()
            params.clear()
            params["status"] = "all"
        columns, rows, selections, database_page = (
            prepare_answer_table(
                festival,
                params,
                template=template,
                include_hidden=export_mode == "all",
                paginate=not export_mode,
                stream=bool(export_mode),
            )
            if template
            else ([], [], {}, None)
        )
        if export_mode:
            if not template:
                raise SuspiciousOperation("Неизвестный режим выгрузки.")
            allowed = {key for key, _ in FIXED_COLUMNS} | {
                f"field_{field.pk}" for field in columns
            }
            selected_columns = (
                allowed if export_mode == "all" else set(request.GET.getlist("column"))
            )
            if not selected_columns or not selected_columns <= allowed:
                raise SuspiciousOperation("Выберите столбцы для выгрузки.")
            visible_columns = (
                set(request.GET.getlist("column"))
                if export_mode == "all" and request.GET.get("column_state") == "1"
                else None
            )
            if visible_columns is not None and not visible_columns <= allowed:
                raise SuspiciousOperation("Неизвестный столбец.")
            row_iterator = iter(rows)
            first_row = next(row_iterator, None)
            if first_row is None:
                messages.warning(request, "Нет анкет для выгрузки.")
                query = request.GET.copy()
                query.pop("export", None)
                query.pop("column", None)
                return redirect(f"{request.path}?{query.urlencode()}")
            return export_xlsx(
                chain((first_row,), row_iterator),
                columns,
                selected_columns,
                self,
                visible_columns=visible_columns,
                filename=export_filename(
                    "Ответы анкет",
                    export_mode,
                    festival=festival,
                    template=template,
                ),
            )
        filters, service_filters = answer_option_filters(columns, selections)
        fee_filters = (
            [
                {
                    "label": field.label,
                    "name": "fee_status",
                    "options": [
                        {
                            "value": f"{field.pk}:{value}",
                            "label": label,
                            "checked": f"{field.pk}:{value}"
                            in request.GET.getlist("fee_status"),
                        }
                        for value, label in (
                            ("yes", "Зафиксирован"),
                            ("no", "Не зафиксирован"),
                        )
                    ],
                }
                for field in template.form_fields.filter(
                    field_type="datefee", is_active=True
                )
            ]
            if template
            else []
        )
        page = (
            database_page
            if database_page is not None
            else Paginator(rows, 10).get_page(request.GET.get("p"))
        )
        query = request.GET.copy()
        query.pop("p", None)
        status_options = []
        for value, label in (
            ("all", "Все"),
            ("active", "Активные"),
            ("archived", "В архиве"),
            ("withdrawn", "Отозванные"),
        ):
            status_query = query.copy()
            status_query["status"] = value
            status_options.append(
                {
                    "value": value,
                    "label": label,
                    "url": f"?{status_query.urlencode()}",
                    "selected": request.GET.get("status", "active") == value,
                }
            )

        ordering = query.get("sort", "").split(",") if query.get("sort") else []

        def sort_link(items):
            params = query.copy()
            if items:
                params["sort"] = ",".join(items)
            else:
                params.pop("sort", None)
            return f"?{params.urlencode()}"

        def sortable_header(key, label):
            items = list(ordering)
            index = next(
                (i for i, value in enumerate(items) if value.lstrip("-") == key), None
            )
            if index is None:
                items.append(key)
                return format_html('<a href="{}">{}</a>', sort_link(items), label)
            current = items[index]
            if current.startswith("-"):
                items.pop(index)
            else:
                items[index] = f"-{key}"
            icon = "arrow_upward" if current.startswith("-") else "arrow_downward"
            priority = str(index + 1) if len(ordering) > 1 else ""
            return format_html(
                '<div class="answer-sort"><a href="{}">{} <span class="admin-sort-icon material-symbols-outlined" aria-hidden="true">{}</span> <span>{}</span></a></div>',
                sort_link(items),
                label,
                icon,
                priority,
            )

        def primary_sort(key):
            if ordering and ordering[0].lstrip("-") == key:
                return "descending" if ordering[0].startswith("-") else "ascending"
            return ""

        if database_page is not None and hasattr(database_page, "money_values"):
            money_values = database_page.money_values
        elif database_page is not None:
            extrema = database_page.paginator.object_list.aggregate(
                min_total=Min("registry_total"),
                max_total=Max("registry_total"),
                min_paid=Min("paid_amount"),
                max_paid=Max("paid_amount"),
                min_balance=Min("registry_balance"),
                max_balance=Max("registry_balance"),
            )
            money_values = extrema.values()
        else:
            money_values = (
                value
                for row in rows
                for value in (
                    row["application"].registry_total,
                    row["application"].paid_amount,
                    row["application"].registry_balance,
                )
            )
        money_chars = max(
            (
                len(number_format(value or 0, decimal_pos=2, force_grouping=True))
                for value in money_values
            ),
            default=8,
        )
        money_width = max(100, (money_chars + 2) * 9 + 24)
        widths = {
            "number": 90,
            "day": 120,
            "time": 90,
            "datetime": 165,
            "textarea": 200,
        }
        column_widths = {
            field.pk: widths.get(field.field_type, 170) for field in columns
        }
        for field in columns:
            field.answer_width = column_widths[field.pk]
        headers = [
            {
                "class": f"answer-column-fixed-{key} "
                + (
                    "answer-column-money"
                    if key in ("total", "paid", "balance")
                    else "answer-column-default"
                ),
                "content": sortable_header(key, label),
                "sort": primary_sort(key),
            }
            for key, label in (
                ("owner", "Владелец"),
                ("fees", "Платы по дате"),
                ("total", "Сумма"),
                ("paid", "Внесено"),
                ("balance", "Итого"),
            )
        ]
        headers.extend(
            {
                "class": f"answer-column-{field.pk}",
                "sort": primary_sort(f"field_{field.pk}"),
                "content": sortable_header(
                    f"field_{field.pk}",
                    field.label + (" · Скрыт" if not field.is_active else ""),
                ),
            }
            for field in columns
        )
        for row in page:
            row["values"] = [
                {
                    "text": ", ".join(row["cells"].get(field.pk, [])),
                    "long_text": field.field_type == "textarea"
                    and len(", ".join(row["cells"].get(field.pk, []))) > 100,
                }
                for field in columns
            ]
            application = row["application"]
            row["fees"] = self.fees_display(application)
            row["total"] = self.total_display(application)
            row["paid"] = self.paid_display(application)
            row["balance"] = self.balance_display(application)
        rendered_rows = []
        for row in page:
            application = row["application"]
            owner = application.owner
            name = (
                (owner.get_full_name() or owner.email) if owner else "Владелец удалён"
            )
            cells = [
                {
                    "class": "answer-column-fixed-owner",
                    "content": format_html(
                        '<a href="{}">{}<small class="block mt-1">{}</small></a>',
                        reverse(
                            "admin:applications_application_change",
                            args=[application.pk],
                        ),
                        name,
                        self.application_status(application),
                    ),
                },
                {"class": "answer-column-fixed-fees", "content": row["fees"]},
                {
                    "class": "answer-column-money answer-column-fixed-total",
                    "content": row["total"],
                },
                {
                    "class": "answer-column-money answer-column-fixed-paid",
                    "content": row["paid"],
                },
                {
                    "class": "answer-column-money answer-column-fixed-balance",
                    "content": row["balance"],
                },
            ]
            for field, value in zip(columns, row["values"], strict=True):
                content = value["text"] or "—"
                if value["long_text"]:
                    content = format_html(
                        '<details class="answer-table__long"><summary><span class="answer-table__preview">{}</span><span class="answer-table__expand" aria-label="Показать ответ полностью">...</span><span class="answer-table__collapse">скрыть ⌃</span></summary><div class="answer-table__value">{}</div></details>',
                        Truncator(content).chars(100, truncate=""),
                        content,
                    )
                else:
                    content = format_html(
                        '<span class="answer-table__value">{}</span>', content
                    )
                cells.append({"class": f"answer-column-{field.pk}", "content": content})
            rendered_rows.append(cells)
        return TemplateResponse(
            request,
            "admin/applications/answer_table.html",
            {
                **self.admin_site.each_context(request),
                "title": "Ответы анкет",
                "answer_data": {"headers": headers, "rows": rendered_rows},
                "content_title": "Ответы анкет",
                "can_add_application": self.has_add_permission(request),
                "festivals": festivals,
                "festival": festival,
                "columns": columns,
                "filters": filters,
                "service_filters": service_filters,
                "fee_filters": fee_filters,
                "fixed_columns": FIXED_COLUMNS,
                "status_options": status_options,
                "balance_label": dict(BalanceFilter.labels).get(
                    request.GET.get("balance")
                ),
                "page_obj": page,
                "page_range": page.paginator.get_elided_page_range(page.number),
                "status": request.GET.get("status", "active"),
                "query_without_page": query.urlencode(),
                "search_params": [
                    (key, value)
                    for key, values in query.lists()
                    if key != "q"
                    for value in values
                ],
                "festival_select": festival_widget.render("festival", selected),
                "template_select": template_widget.render(
                    "template", template.pk if template else ""
                ),
                "selected_template": template,
                "media": self.media + festival_widget.media + template_widget.media,
                "money_width": money_width,
                "table_width": 340
                + 3 * money_width
                + sum(field.answer_width for field in columns if field.is_active),
            },
        )

    def get_search_results(self, request, queryset, search_term):
        for term in smart_split(search_term):
            if term.startswith(('"', "'")) and term[0] == term[-1]:
                term = unescape_string_literal(term)
            answers = (
                ApplicationAnswer.objects.filter(
                    application_id=OuterRef("pk"), field__field_type="text"
                )
                .annotate(answer_text=AnswerText(F("value")))
                .filter(answer_text__icontains=term)
            )
            queryset = queryset.filter(
                Q(owner__email__icontains=term)
                | Q(owner__first_name__icontains=term)
                | Q(owner__last_name__icontains=term)
                | Q(Exists(answers))
            )
        return queryset, False

    @admin.display(description="Внесено", ordering="paid_amount")
    def paid_display(self, obj):
        return self.money(obj.paid_amount)

    def get_queryset(self, request):
        queryset = (
            super()
            .get_queryset(request)
            .exclude(status="draft")
            .select_related("owner", "festival", "template")
        )
        queryset = queryset.filter(festival__in=managed_festivals(request.user))
        match = request.resolver_match
        if match and match.url_name == "applications_application_changelist":
            queryset = queryset.filter(
                festival__in=managed_festivals(request.user, apply_preference=True)
            )
            template = registry_template(request)
            queryset = (
                queryset.filter(template=template) if template else queryset.none()
            )
            queryset = annotate_registry(queryset)
            queryset = queryset.prefetch_related(
                Prefetch(
                    "answers",
                    queryset=ApplicationAnswer.objects.select_related("field"),
                ),
                "fee_locks__field",
                "template__form_fields",
            )
        return queryset

    @admin.display(description="Участник")
    def participant_label(self, obj):
        return format_html(
            '{}<small class="block mt-1">{}</small>',
            obj.display_name,
            self.application_status(obj),
        )

    @admin.display(description="Владелец", ordering="owner__last_name")
    def owner_label(self, obj):
        if not obj.owner_id:
            return "Владелец удалён"
        return format_html(
            '{}<small class="block">{}</small>',
            obj.owner.get_full_name() or "Имя не указано",
            obj.owner.email,
        )

    def registry_fees(self, obj):
        if (
            get_effective_status(obj.festival) == "archived"
            and obj.financial_snapshot_current
            and obj.financial_snapshot
        ):
            return obj.financial_snapshot["fees"]
        locks = {lock.field_id: lock for lock in obj.fee_locks.all()}
        return [
            {"label": field.label, "locked_at": locks.get(field.pk)}
            for field in obj.template.form_fields.all()
            if field.field_type == "datefee" and field.is_active
        ]

    @staticmethod
    def money(value):
        return f"{number_format(value, decimal_pos=2, force_grouping=True)} ₽"

    @admin.display(description="Платы по дате")
    def fees_display(self, obj):
        fees = self.registry_fees(obj)
        return (
            format_html_join(
                "",
                '<span class="registry-fee">{} <span class="material-symbols-outlined registry-fee__icon registry-fee__icon--{}" role="img" aria-label="{}" title="{}">{}</span></span>',
                (
                    (
                        fee["label"],
                        "locked" if fee.get("locked_at") else "unlocked",
                        "Зафиксирована" if fee.get("locked_at") else "Не зафиксирована",
                        "Зафиксирована" if fee.get("locked_at") else "Не зафиксирована",
                        "check_circle" if fee.get("locked_at") else "cancel",
                    )
                    for fee in fees
                ),
            )
            or "—"
        )

    @admin.display(description="Сумма", ordering="registry_total")
    def total_display(self, obj):
        if obj.registry_total is None:
            return "Недоступно"
        return self.money(obj.registry_total)

    @admin.display(description="Итого", ordering="registry_balance")
    def balance_display(self, obj):
        if obj.registry_total is None:
            return "Недоступно"
        if obj.registry_due:
            return format_html(
                '<span class="application-balance application-balance--due">Долг<br>{}</span>',
                self.money(obj.registry_due),
            )
        if obj.registry_overpaid:
            return format_html(
                '<span class="application-balance application-balance--overpaid">Переплата<br>{}</span>',
                self.money(obj.registry_overpaid),
            )
        return "Полный расчёт"

    @admin.display(description="Изменена", ordering="updated_at")
    def modified_display(self, obj):
        from django.utils import timezone

        return timezone.localtime(obj.updated_at).strftime("%d.%m.%Y %H:%M")

    @admin.display(description="Статус", ordering="status")
    def application_status(self, obj):
        state = obj.status
        if obj.status == "active" and get_effective_status(obj.festival) == "archived":
            state = "archived"
        return render_to_string(
            "components/application_status.html",
            {
                "status": state,
                "archived": state == "archived",
                "label": Application.Status(state).label,
            },
        )

    def has_delete_permission(self, request, obj=None):
        return False

    def history_view(self, request, object_id, extra_context=None):
        get_object_or_404(self.get_queryset(request), pk=object_id)
        return super().history_view(request, object_id, extra_context)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and (
            obj is None or self.editable(obj)
        )

    def editable(self, obj):
        return (
            obj.status == "active"
            and obj.owner_id is not None
            and get_effective_status(obj.festival) in ("open", "running")
        )

    def can_restore(self, request, obj):
        return bool(
            obj
            and obj.status == "withdrawn"
            and obj.owner_id
            and obj.owner.is_active
            and get_effective_status(obj.festival) in ("open", "running")
            and super().has_change_permission(request, obj)
        )

    def can_change_payment(self, request, obj):
        return bool(
            obj and payment_allowed(obj) and super().has_change_permission(request, obj)
        )

    def payment_object(self, request, pk):
        # Amount and revision must come from the same database snapshot.
        return get_object_or_404(
            self.get_queryset(request).annotate(
                payment_audit_id=Subquery(
                    AuditEvent.objects.filter(application_id=OuterRef("pk"))
                    .order_by("-pk")
                    .values("pk")[:1]
                )
            ),
            pk=pk,
        )

    def payment_version(self, request, obj):
        return signing.dumps(
            {
                "actor": request.user.pk,
                "application": obj.pk,
                "festival": obj.festival_id,
                "audit_id": obj.payment_audit_id,
                "operation_id": str(uuid4()),
            },
            salt="billing.admin",
        )

    def payment_response(
        self, request, obj, form, *, status=200, payment_version=None, **result
    ):
        current = self.payment_object(request, obj.pk)
        totals = calc_application_total(current)
        balance = balance_presentation(totals["due"], totals["overpaid"])
        return JsonResponse(
            {
                "amount_display": number_format(
                    current.paid_amount, decimal_pos=2, force_grouping=True
                ),
                "paid_kopecks": str(int(current.paid_amount * 100)),
                "balance_state": balance["state"],
                "balance_label": balance["label"],
                "balance_amount_display": balance["amount_display"],
                "balance_display": ": ".join(
                    part
                    for part in (balance["label"], balance["amount_display"])
                    if part
                ),
                "payment_version": payment_version
                or self.payment_version(request, current),
                "can_change_payment": self.can_change_payment(request, current),
                "errors": financial_form_errors(form),
                **result,
            },
            status=status,
        )

    @staticmethod
    def payment_message(action, amount):
        amount_display = number_format(amount, decimal_pos=2, force_grouping=True)
        return {
            "add": f"Прибавлено {amount_display} ₽.",
            "subtract": f"Вычтено {amount_display} ₽.",
            "set": f"Внесённая сумма установлена: {amount_display} ₽.",
        }[action]

    def payment_view(self, request, obj):
        json_request = "application/json" in request.headers.get("Accept", "")
        form = PaymentForm(request.POST if request.method == "POST" else None)
        if request.method == "GET":
            token = request.headers.get("X-Payment-Version")
            if not token:
                return self.payment_response(request, obj, form)
            if not self.can_change_payment(request, obj):
                return self.payment_response(
                    request,
                    obj,
                    form,
                    status=403,
                    errors=["Изменение оплаты этой анкеты недоступно."],
                )
            try:
                snapshot = signing.loads(token, salt="billing.admin")
                if (
                    snapshot["actor"] != request.user.pk
                    or snapshot["application"] != obj.pk
                    or snapshot["festival"] != obj.festival_id
                ):
                    raise signing.BadSignature
                operation_id = UUID(str(snapshot["operation_id"]))
            except (
                signing.BadSignature,
                TypeError,
                KeyError,
                ValueError,
                ValidationError,
            ):
                return self.payment_response(
                    request,
                    obj,
                    form,
                    status=409,
                    errors=[
                        "Не удалось подтвердить операцию. Откройте анкету заново и проверьте оплату."
                    ],
                )
            operation = PaymentOperation.objects.filter(
                pk=operation_id, actor=request.user, application=obj
            ).first()
            if operation is None:
                return self.payment_response(
                    request,
                    obj,
                    form,
                    payment_version=token,
                    operation_status="pending",
                )
            return self.payment_response(
                request,
                obj,
                form,
                operation_status="completed",
                operation_action=operation.action,
                operation_amount=number_format(
                    operation.amount, decimal_pos=2, force_grouping=True
                ),
                message=self.payment_message(operation.action, operation.amount),
            )
        if not self.can_change_payment(request, obj):
            if json_request:
                return JsonResponse(
                    {
                        "errors": ["Изменение оплаты этой анкеты недоступно."],
                        "can_change_payment": False,
                    },
                    status=403,
                )
            raise PermissionDenied
        status = 200
        try:
            snapshot = signing.loads(
                request.POST.get("payment_version"), salt="billing.admin", max_age=3600
            )
            if (
                snapshot["actor"] != request.user.pk
                or snapshot["application"] != obj.pk
                or snapshot["festival"] != obj.festival_id
            ):
                raise signing.BadSignature
            answers = read_financial_answer_version(
                request, obj, json_request=json_request
            )
            if form.is_valid():
                change = change_paid_amount(
                    festival_id=obj.festival_id,
                    application_id=obj.pk,
                    actor=request.user,
                    action=request.POST.get("payment_action"),
                    amount=form.cleaned_data["amount"],
                    expected_audit_id=snapshot["audit_id"],
                    operation_id=snapshot["operation_id"],
                )
                message = self.payment_message(
                    request.POST.get("payment_action"), form.cleaned_data["amount"]
                )
                if change.replayed:
                    message = f"Эта операция уже выполнена. {message}"
                if json_request:
                    answer_version, stale = advance_financial_answer_version(
                        answers, change, replayed=change.replayed
                    )
                    warning = ""
                    if stale:
                        warning = (
                            "Анкета изменилась в другом окне. Введённые ответы сохранены на странице; "
                            "перед их сохранением нужно проверить актуальные данные."
                        )
                    return self.payment_response(
                        request,
                        obj,
                        form,
                        message=message,
                        answer_version=answer_version,
                        warning=warning,
                    )
                messages.success(request, message)
                return redirect("admin:applications_application_change", obj.pk)
        except (signing.BadSignature, TypeError, KeyError):
            form.add_error(
                None,
                "Подтверждение оплаты устарело. Проверьте сумму и повторите действие.",
            )
            status = 409
        except ValidationError as exc:
            form.add_error(None, exc)
            status = 409
        except PermissionDenied as exc:
            if not json_request:
                raise
            form.add_error(None, str(exc))
            status = 403
        except (Application.DoesNotExist, Festival.DoesNotExist):
            raise Http404 from None
        if json_request:
            return self.payment_response(request, obj, form, status=status)
        return form, status

    def withdrawal_confirmation(self, request, obj, version, *, notice=""):
        modal = request.headers.get("HX-Request") == "true"
        hidden = (
            WithdrawalDialogForm(request=request, object_id=obj.pk)
            if modal
            else forms.Form()
        )
        hidden.fields["version"] = forms.CharField(
            initial=version, widget=forms.HiddenInput
        )
        hidden.fields["action"] = forms.CharField(
            initial="withdraw", widget=forms.HiddenInput
        )
        if modal:
            hidden.notice = notice
            hidden.subject = str(obj)
            return render(
                request,
                "unfold/helpers/dialog.html",
                {
                    "dialog": {"title": "Отозвать анкету"},
                    "form": hidden,
                    "form_submit_text": "Отозвать анкету",
                },
            )
        return TemplateResponse(
            request,
            "admin/festivals/confirm_action.html",
            {
                **self.admin_site.each_context(request),
                "opts": self.model._meta,
                "original": obj,
                "title": "Отозвать анкету",
                "description": "Анкета будет отозвана и перенесена в архив пользователя. Ответы и выбранные услуги сохранятся. Организатор сможет восстановить участие, пока фестиваль принимает заявки или проходит.",
                "form": hidden,
                "confirm_label": "Отозвать анкету",
                "confirm_variant": "draft",
                "cancel_url": request.path,
            },
        )

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        if request.GET.get("export"):
            return self.export_changelist(request)
        festivals = selectable_festivals(request.user)
        selected = request.GET.get("festival__id__exact")
        return super().changelist_view(
            request,
            {
                **(extra_context or {}),
                "festival_choices": festivals,
                "selected_festival": str(selected or ""),
            },
        )

    def owner_selector(self, request):
        festivals = [
            f
            for f in ordered_festivals(request.user)
            if get_effective_status(f) in ("open", "running")
        ]
        params = request.GET.copy()
        previous_filters = QueryDict(params.get("_changelist_filters", ""))
        if "festival" not in params and previous_filters.get("festival__id__exact"):
            params["festival"] = previous_filters["festival__id__exact"]
            if previous_filters.get("application_template"):
                params["template"] = previous_filters["application_template"]
        selector = forms.Form(params if params.get("owner") else None, initial=params)
        selector.fields["festival"] = forms.ModelChoiceField(
            Festival.objects.filter(pk__in=[f.pk for f in festivals]),
            label="Фестиваль",
            widget=UnfoldAdminSelectWidget,
        )
        owners = get_user_model().objects.filter(is_active=True)
        selected = params.get("festival", "")
        festival = next((item for item in festivals if str(item.pk) == selected), None)
        if festival:
            templates = festival.application_templates.filter(is_active=True)
            selector.fields["template"] = forms.ModelChoiceField(
                templates,
                label="Шаблон анкеты",
                widget=UnfoldAdminSelectWidget,
                required=templates.count() != 1,
                empty_label="Выберите шаблон",
            )
        selector.fields["owner"] = forms.ModelChoiceField(
            owners.order_by("email"),
            label="Владелец",
            empty_label="Выберите пользователя",
            widget=UnfoldAdminSelectWidget,
        )
        selector.fields["festival"].choices = [
            ("", "Выберите фестиваль"),
            *[(f.pk, f.name) for f in festivals],
        ]
        return selector

    @transaction.atomic
    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        obj = (
            get_object_or_404(self.get_queryset(request), pk=object_id)
            if object_id
            else None
        )
        allowed = (
            self.has_view_or_change_permission(request, obj)
            if obj
            else self.has_add_permission(request)
        )
        if not allowed:
            raise PermissionDenied
        fee_post = request.method == "POST" and request.POST.get("action") == "fee_lock"
        fee_refresh = (
            request.method == "GET"
            and request.GET.get("fee_status") == "1"
            and "application/json" in request.headers.get("Accept", "")
        )
        if fee_post or fee_refresh:
            if obj is None:
                raise PermissionDenied
            return self.fee_view(request, obj)
        selector = self.owner_selector(request)
        festival = obj.festival if obj else None
        owner = obj.owner if obj else None
        template = obj.template if obj else None
        token = request.POST.get("version")
        error = None
        status = 200
        payment_post = (
            request.method == "POST" and request.POST.get("action") == "payment"
        )
        payment_form = PaymentForm(request.POST if payment_post else None)
        payment_refresh = (
            request.method == "GET"
            and request.GET.get("payment_status") == "1"
            and "application/json" in request.headers.get("Accept", "")
        )
        if payment_post or payment_refresh:
            if obj is None:
                raise PermissionDenied
            result = self.payment_view(request, obj)
            if not isinstance(result, tuple):
                return result
            payment_form, status = result
        if not obj and request.method == "GET" and selector.is_valid():
            festival, owner = (
                selector.cleaned_data["festival"],
                selector.cleaned_data["owner"],
            )
            template = (
                selector.cleaned_data.get("template")
                or festival.application_templates.filter(is_active=True).first()
            )
        snapshot = None
        if request.method == "POST" and not payment_post:
            action = request.POST.get("action", "")
            if action not in ("", "restore", "withdraw"):
                raise PermissionDenied
            if action == "restore" and not self.can_restore(request, obj):
                raise PermissionDenied
            try:
                snapshot = signing.loads(token, salt="applications.admin", max_age=3600)
                if snapshot["actor"] != request.user.pk or snapshot["application"] != (
                    obj.pk if obj else None
                ):
                    raise signing.BadSignature
                if action == "restore" and not snapshot.get("restoring"):
                    raise signing.BadSignature
                if not obj:
                    festival = get_object_or_404(
                        managed_festivals(request.user), pk=snapshot["festival"]
                    )
                    template = get_object_or_404(
                        festival.application_templates, pk=snapshot["template"]
                    )
                    owner = get_object_or_404(
                        get_user_model(), pk=snapshot["owner"], is_active=True
                    )
                    if not snapshot.get("creation_id"):
                        raise signing.BadSignature
            except (signing.BadSignature, TypeError, KeyError):
                error, status = "Подтверждение устарело. Откройте форму заново.", 409
        form = (
            application_form(
                festival,
                obj or Application(festival=festival, template=template),
                data=request.POST
                if error and request.POST.get("action") != "withdraw"
                else None,
                require_complete=True,
            )
            if template
            else None
        )
        restoring = bool(
            obj
            and self.can_restore(request, obj)
            and (
                request.GET.get("restore") == "1"
                or request.POST.get("action") == "restore"
            )
        )
        editable = (
            self.has_change_permission(request, obj)
            if obj
            else self.has_add_permission(request)
        )
        editable = editable or restoring
        if request.method == "POST" and not payment_post and snapshot and not error:
            if not editable:
                raise PermissionDenied
            try:
                if request.POST.get("action") == "withdraw":
                    if obj is None:
                        raise PermissionDenied
                    obj = withdraw_application(
                        obj.pk,
                        actor=request.user,
                        organizer=True,
                        expected_updated_at=snapshot["updated_at"],
                    )
                    self.log_change(request, obj, "Анкета отозвана")
                    messages.success(
                        request, "Анкета отозвана и перенесена в архив пользователя."
                    )
                    if request.headers.get("HX-Request") == "true":
                        return HttpResponse(
                            headers={
                                "HX-Redirect": reverse(
                                    "admin:applications_application_change",
                                    args=[obj.pk],
                                )
                            }
                        )
                    return redirect("admin:applications_application_change", obj.pk)
                data = request.POST.copy()
                for key in ("version", "action", "csrfmiddlewaretoken", "_save"):
                    data.pop(key, None)
                if restoring:
                    saved, form = restore_organizer_application(
                        obj.pk,
                        actor=request.user,
                        data=data,
                        revision=snapshot["revision"],
                        expected_updated_at=snapshot["updated_at"],
                    )
                else:
                    saved, form = save_organizer_application(
                        actor=request.user,
                        data=data,
                        application_id=obj.pk if obj else None,
                        festival_id=None if obj else festival.pk,
                        template_id=None if obj else template.pk,
                        owner_id=owner.pk,
                        revision=snapshot["revision"],
                        expected_updated_at=snapshot["updated_at"],
                        creation_id=snapshot["creation_id"] if obj is None else None,
                    )
                if form.is_valid():
                    if obj:
                        self.log_change(
                            request,
                            saved,
                            "Анкета восстановлена"
                            if restoring
                            else "Ответы анкеты изменены",
                        )
                    else:
                        self.log_addition(request, saved, "Анкета создана")
                    messages.success(
                        request,
                        "Анкета восстановлена. Участие активно."
                        if restoring
                        else "Изменения анкеты сохранены.",
                    )
                    return redirect("admin:applications_application_change", saved.pk)
                status = 409 if form.non_field_errors() else 200
            except ApplicationAlreadyCreated as result:
                created = (
                    self.get_queryset(request).filter(pk=result.application_id).first()
                )
                if created is None or not self.has_view_or_change_permission(
                    request, created
                ):
                    raise PermissionDenied from None
                messages.info(
                    request, "Эта форма уже сохранена. Открыта созданная ранее анкета."
                )
                return redirect("admin:applications_application_change", created.pk)
            except (ValidationError, PermissionDenied) as exc:
                error, status = (
                    " ".join(exc.messages)
                    if isinstance(exc, ValidationError)
                    else str(exc),
                    409,
                )
                form = application_form(
                    festival,
                    obj or Application(festival=festival, template=template),
                    data=data if request.POST.get("action") != "withdraw" else None,
                    require_complete=True,
                )
            except (Application.DoesNotExist, Festival.DoesNotExist):
                raise Http404 from None
        if obj:
            obj = self.payment_object(request, obj.pk)
            restoring = restoring and self.can_restore(request, obj)
            editable = self.has_change_permission(request, obj) or restoring
        return self.render_application_form(
            request,
            obj=obj,
            festival=festival,
            owner=owner,
            selector=selector,
            template=template,
            form=form,
            restoring=restoring,
            editable=editable,
            error=error,
            status=status,
            payment_form=payment_form,
        )

    def render_application_form(
        self,
        request,
        *,
        obj,
        festival,
        owner,
        selector,
        template,
        form,
        restoring,
        editable,
        error,
        status,
        payment_form,
    ):
        form_context = application_form_context(form, obj)
        fee_context = self.fee_context(request, obj)
        if form:
            for field in form.fields.values():
                if not isinstance(
                    field.widget,
                    (
                        forms.CheckboxInput,
                        forms.CheckboxSelectMultiple,
                        forms.RadioSelect,
                    ),
                ):
                    field.widget.attrs["class"] = (
                        UnfoldAdminTextInputWidget().attrs.get("class", "")
                    )
            if not editable:
                for field in form.fields.values():
                    field.disabled = True
        version = ""
        if request.method == "POST" and request.POST.get("action") not in (
            "payment",
            "withdraw",
        ):
            version = request.POST.get("version", "")
        elif template:
            version = signing.dumps(
                {
                    "actor": request.user.pk,
                    "application": obj.pk if obj else None,
                    "festival": festival.pk,
                    "owner": owner.pk if owner else None,
                    "creation_id": str(uuid4()) if obj is None else None,
                    "updated_at": obj.updated_at.isoformat() if obj else None,
                    "template": template.pk,
                    "revision": schema_revision(festival, template=template),
                    "restoring": restoring,
                },
                salt="applications.admin",
            )
        if request.method == "GET" and request.GET.get("confirm") == "withdraw":
            if obj is None or not self.has_change_permission(request, obj):
                raise PermissionDenied
            return self.withdrawal_confirmation(request, obj, version)
        if (
            request.headers.get("HX-Request") == "true"
            and request.POST.get("action") == "withdraw"
            and error
            and obj
        ):
            return self.withdrawal_confirmation(request, obj, version, notice=error)
        answer_conflict = (
            status == 409
            and festival is not None
            and request.method == "POST"
            and request.POST.get("action") not in ("payment", "withdraw")
        )
        submitted_fields = {}
        if answer_conflict and form:
            for key in request.POST:
                if not key.startswith("field_"):
                    continue
                values = request.POST.getlist(key)
                field = form.fields.get(key)
                if (
                    not editable
                    or field is None
                    or (
                        isinstance(field, forms.ChoiceField)
                        and any(
                            value and not field.valid_value(value) for value in values
                        )
                    )
                ):
                    submitted_fields[key] = values
        removed_answers = []
        if submitted_fields:
            fields = {
                f"field_{field.pk}": field
                for field in template.form_fields.prefetch_related(
                    "options", "service_options"
                )
            }
            for key, values in submitted_fields.items():
                field = fields.get(key)
                if field and field.field_type in (
                    "single",
                    "multi",
                    "service",
                    "service1",
                ):
                    options = (
                        field.service_options.all()
                        if field.field_type in ("service", "service1")
                        else field.options.all()
                    )
                    labels = {str(option.pk): option.label for option in options}
                    values = [labels.get(value, value) for value in values]
                removed_answers.append((field.label if field else key, values))
        return TemplateResponse(
            request,
            "admin/applications/edit.html",
            {
                **self.admin_site.each_context(request),
                **form_context,
                **fee_context,
                "opts": self.model._meta,
                "adminform": AdminForm(form or selector, [], {}, model_admin=self),
                "form_classes": {},
                "media": self.media + (form or selector).media,
                "title": "Анкета" if obj else "Добавить анкету",
                "original": obj,
                "change": bool(obj),
                "add": obj is None,
                "can_restore": self.can_restore(request, obj),
                "restoring": restoring,
                "can_withdraw": bool(
                    obj and self.has_change_permission(request, obj) and not restoring
                ),
                "display_status": self.application_status(obj) if obj else "",
                "selector": selector,
                "selected_template": template,
                "festival": festival,
                "owner": owner,
                "is_popup": False,
                "save_as": False,
                "has_add_permission": self.has_add_permission(request),
                "has_change_permission": editable,
                "has_view_permission": True,
                "has_delete_permission": False,
                "has_editable_inline_admin_formsets": False,
                "preview_form": form,
                "editable": editable,
                "version": version,
                "error": error,
                "answer_conflict": answer_conflict,
                "removed_answers": removed_answers,
                "payment_form": payment_form,
                "can_change_payment": self.can_change_payment(request, obj),
                "payment_version": self.payment_version(request, obj) if obj else "",
            },
            status=status,
        )
