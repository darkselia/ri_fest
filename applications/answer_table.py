"""Prepare organizer answer rows and filters for a single festival."""

from collections import defaultdict, deque
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import SuspiciousOperation
from django.core.paginator import Paginator
from django.db.models import F, Prefetch, prefetch_related_objects

from billing.registry import annotate_registry
from festivals.services import get_effective_status

from .forms import display_datetime
from .models import Application, ApplicationAnswer, ApplicationServiceSelection


def paginate_filtered_rows(rows, requested_page):
    try:
        number = int(requested_page)
    except (TypeError, ValueError):
        number = 1
    selected = []
    last = deque(maxlen=10)
    extrema = [None] * 6
    count = 0
    for count, row in enumerate(rows, start=1):
        if number > 0 and (count - 1) // 10 + 1 == number:
            selected.append(row)
        last.append(row)
        app = row["application"]
        for index, value in enumerate(
            (app.registry_total, app.paid_amount, app.registry_balance)
        ):
            if value is None:
                continue
            low, high = index * 2, index * 2 + 1
            extrema[low] = value if extrema[low] is None else min(extrema[low], value)
            extrema[high] = (
                value if extrema[high] is None else max(extrema[high], value)
            )
    page = Paginator(range(count), 10).get_page(requested_page)
    if page.number != number:
        remaining = count - (page.number - 1) * 10
        selected = list(last)[-remaining:] if remaining else []
    page.object_list = selected
    page.money_values = [value for value in extrema if value is not None]
    return selected, page


def prepare_answer_table(
    festival,
    params,
    *,
    template=None,
    include_hidden=False,
    paginate=False,
    stream=False,
):
    template = template or festival.application_templates.first()
    if template is None:
        return [], [], {}, None
    fields = list(
        template.form_fields.exclude(field_type__in=("info", "datefee"))
        .prefetch_related("options", "service_options")
        .order_by("order", "pk")
    )
    for field in fields:
        field.festival = festival
    archived = get_effective_status(festival) == "archived"
    status = params.get("status", "active")
    if status not in ("all", "active", "archived", "withdrawn"):
        raise SuspiciousOperation("Неизвестный статус анкеты.")
    queryset = annotate_registry(
        Application.objects.filter(template=template)
        .exclude(status="draft")
        .select_related("owner", "festival", "template")
        .prefetch_related(
            "answers",
            "service_selections__option__field",
            "fee_locks__field",
            "template__form_fields",
        )
        .order_by("-updated_at", "-pk")
    )
    if status == "active":
        queryset = queryset.none() if archived else queryset.filter(status="active")
    elif status == "archived":
        queryset = (
            queryset.filter(status__in=("active", "archived"))
            if archived
            else queryset.filter(status="archived")
        )
    elif status == "withdrawn":
        queryset = queryset.filter(status="withdrawn")

    balance = params.get("balance", "")
    if balance == "due":
        queryset = queryset.filter(registry_due__gt=0)
    elif balance == "overpaid":
        queryset = queryset.filter(registry_overpaid__gt=0)
    elif balance == "settled":
        queryset = queryset.filter(registry_due=0, registry_overpaid=0)
    elif balance:
        raise SuspiciousOperation("Неизвестный фильтр баланса.")

    fee_fields = list(template.form_fields.filter(field_type="datefee", is_active=True))
    fee_options = {
        f"{field.pk}:{state}" for field in fee_fields for state in ("yes", "no")
    }
    fee_filters = set(params.getlist("fee_status")) - {""}
    if not fee_filters <= fee_options:
        raise SuspiciousOperation("Неизвестный фильтр платы по дате.")

    field_map = {str(field.pk): field for field in fields}
    option_labels = {
        field.pk: {str(option.pk): option.label for option in field.options.all()}
        for field in fields
        if field.field_type in ("single", "multi")
    }
    selections = {}
    for key in params:
        if not key.startswith("answer_"):
            continue
        field = field_map.get(key[7:])
        if field is None or field.field_type not in (
            "single",
            "multi",
            "service",
            "service1",
        ):
            raise SuspiciousOperation("Неизвестный вопрос фильтра.")
        options = (
            field.service_options.all()
            if field.field_type in ("service", "service1")
            else field.options.all()
        )
        allowed = {str(option.pk) for option in options}
        values = set(params.getlist(key)) - {""}
        if not values <= allowed:
            raise SuspiciousOperation("Вариант не относится к выбранному вопросу.")
        if values:
            selections[field.pk] = values

    present = set(
        ApplicationAnswer.objects.filter(application__festival=festival)
        .exclude(application__status="draft")
        .values_list("field_id", flat=True)
        .distinct()
    )
    present.update(
        ApplicationServiceSelection.objects.filter(application__festival=festival)
        .exclude(application__status="draft")
        .values_list("option__field_id", flat=True)
        .distinct()
    )
    if archived:
        snapshots = (
            Application.objects.filter(
                festival=festival, financial_snapshot_current=True
            )
            .exclude(status="draft")
            .values_list("financial_snapshot", flat=True)
        )
        for snapshot in snapshots:
            if snapshot:
                present.update(
                    item["field_id"] for item in snapshot.get("services", [])
                )
    columns = [
        field
        for field in fields
        if include_hidden or field.is_active or field.pk in present
    ]
    requested = params.get("sort", "")
    ordering = requested.split(",") if requested else []
    allowed = {"owner", "fees", "total", "paid", "balance"}
    allowed.update(f"field_{field.pk}" for field in columns)
    keys = [item.lstrip("-") for item in ordering]
    if len(keys) != len(set(keys)) or any(
        key not in allowed or item not in (key, f"-{key}")
        for item, key in zip(ordering, keys, strict=True)
    ):
        raise SuspiciousOperation("Неизвестный столбец сортировки.")
    search = params.get("q", "").casefold().split()
    page = None
    sql_ordering = (
        paginate
        and not stream
        and ordering
        and not (search or selections or fee_filters)
        and all(key in ("total", "paid", "balance") for key in keys)
    )
    if sql_ordering:
        columns_by_key = {
            "total": "registry_total",
            "paid": "paid_amount",
            "balance": "registry_balance",
        }
        expressions = []
        for item, key in zip(ordering, keys, strict=True):
            expression = F(columns_by_key[key])
            expressions.append(
                expression.desc(nulls_last=True)
                if item.startswith("-")
                else expression.asc(nulls_last=True)
            )
        queryset = queryset.order_by(*expressions, "-updated_at", "-pk")
    python_ordering = [] if sql_ordering else ordering
    if (
        paginate
        and not stream
        and not (search or selections or fee_filters or python_ordering)
    ):
        page = Paginator(queryset, 10).get_page(params.get("p"))

    def fee_sort_value(snapshot, locked):
        fees = (
            snapshot.get("fees", [])
            if snapshot
            else [
                {"label": field.label, "locked_at": field.pk in locked}
                for field in fee_fields
            ]
        )
        return tuple(
            sorted(
                (fee["label"].casefold(), bool(fee.get("locked_at"))) for fee in fees
            )
        )

    def build_rows(applications, *, compact=False):
        def release(app):
            if compact:
                del app.table_answers, app.table_services, app.table_locks

        for app in applications:
            snapshot = (
                app.financial_snapshot
                if archived
                and app.financial_snapshot_current
                and app.financial_snapshot
                else None
            )
            locked = (
                {
                    item["field_id"]
                    for item in snapshot.get("fees", [])
                    if item.get("locked_at")
                }
                if snapshot
                else {
                    lock.field_id
                    for lock in (app.table_locks if compact else app.fee_locks.all())
                }
            )
            if any(
                (f"{field.pk}:yes" in fee_filters) != (field.pk in locked)
                for field in fee_fields
                if (f"{field.pk}:yes" in fee_filters)
                != (f"{field.pk}:no" in fee_filters)
            ):
                release(app)
                continue
            answers = {
                answer.field_id: answer.value
                for answer in (app.table_answers if compact else app.answers.all())
            }
            services = defaultdict(list)
            if archived and app.financial_snapshot_current and app.financial_snapshot:
                for option in app.financial_snapshot.get("services", []):
                    services[option["field_id"]].append(
                        (str(option["option_id"]), option["label"])
                    )
            else:
                for selection in (
                    app.table_services if compact else app.service_selections.all()
                ):
                    services[selection.option.field_id].append(
                        (str(selection.option_id), selection.option.label)
                    )
            cells = {}
            matches = True
            for field in fields:
                value = answers.get(field.pk)
                if field.field_type in ("service", "service1"):
                    picked = services[field.pk]
                    identifiers = {item[0] for item in picked}
                    display = [item[1] for item in picked]
                elif field.field_type in ("single", "multi"):
                    values = (
                        value
                        if isinstance(value, list)
                        else [value]
                        if value is not None
                        else []
                    )
                    identifiers = {str(item) for item in values}
                    labels = option_labels[field.pk]
                    display = [labels.get(str(item), str(item)) for item in values]
                else:
                    identifiers = set()
                    if field.field_type == "time" and value:
                        value = value[:5]
                    if field.field_type == "datetime" and value:
                        value = display_datetime(value)
                    if field.field_type == "day" and isinstance(value, str) and value:
                        try:
                            value = date.fromisoformat(value).strftime("%d.%m.%Y")
                        except ValueError:
                            pass
                    display = (
                        ["Да" if value else "Нет"]
                        if isinstance(value, bool)
                        else [str(value)]
                        if value is not None and value != ""
                        else []
                    )
                if field.pk in selections and not identifiers.intersection(
                    selections[field.pk]
                ):
                    matches = False
                cells[field.pk] = display
            if not matches:
                release(app)
                continue
            if search:
                owner = app.owner
                searchable = (
                    " ".join(
                        [owner.get_full_name(), owner.email]
                        if owner
                        else ["Владелец удалён"]
                    )
                    + " "
                    + " ".join(value for values in cells.values() for value in values)
                )
                if not all(term in searchable.casefold() for term in search):
                    release(app)
                    continue
            row = {"application": app, "cells": cells}
            if compact and "fees" in keys:
                row["fee_sort"] = fee_sort_value(snapshot, locked)
            release(app)
            yield row

    if stream and not ordering:
        return columns, build_rows(queryset.iterator(chunk_size=200)), selections, None
    compact = (paginate and page is None) or (stream and bool(ordering))
    if compact:
        compact_queryset = queryset.prefetch_related(None).prefetch_related(
            Prefetch("answers", to_attr="table_answers"),
            Prefetch(
                "service_selections",
                queryset=ApplicationServiceSelection.objects.select_related("option"),
                to_attr="table_services",
            ),
            Prefetch("fee_locks", to_attr="table_locks"),
        )
        compact_rows = build_rows(
            compact_queryset.iterator(chunk_size=500), compact=True
        )
        if python_ordering:
            rows = list(compact_rows)
        else:
            rows, page = paginate_filtered_rows(compact_rows, params.get("p"))
    else:
        rows = list(build_rows(page if page is not None else queryset))

    if python_ordering:

        def sort_value(row, key):
            app = row["application"]
            if key == "owner":
                return (
                    (app.owner.get_full_name() or app.owner.email).casefold()
                    if app.owner
                    else ""
                )
            if key in ("total", "paid", "balance"):
                return {
                    "total": app.registry_total,
                    "paid": app.paid_amount,
                    "balance": app.registry_balance,
                }[key] or Decimal(0)
            if key == "fees":
                if "fee_sort" in row:
                    return row["fee_sort"]
                locked_ids = {lock.field_id for lock in app.fee_locks.all()}
                snapshot = (
                    app.financial_snapshot
                    if archived and app.financial_snapshot_current
                    else None
                )
                return fee_sort_value(snapshot, locked_ids)
            field_id = int(key[6:])
            field = field_map[str(field_id)]
            values = row["cells"].get(field_id, [])
            if field.field_type == "number":
                try:
                    return (1, Decimal(values[0])) if values else (0, Decimal(0))
                except InvalidOperation:
                    return (1, Decimal(0))
            if field.field_type == "datetime" and values:
                try:
                    return datetime.strptime(values[0], "%d.%m.%Y %H:%M").isoformat()
                except ValueError:
                    return values[0]
            if field.field_type == "day" and values:
                try:
                    return date.fromisoformat(
                        "-".join(reversed(values[0].split(".")))
                    ).isoformat()
                except ValueError:
                    pass
            return ", ".join(values).casefold()

        for item in reversed(python_ordering):
            key = item.lstrip("-")
            rows.sort(
                key=lambda row: sort_value(row, key), reverse=item.startswith("-")
            )
            if key in ("total", "balance"):
                attribute = "registry_total" if key == "total" else "registry_balance"
                rows.sort(
                    key=lambda row: getattr(row["application"], attribute) is None
                )
    if compact and stream:

        def stream_sorted_rows():
            for start in range(0, len(rows), 200):
                batch = rows[start : start + 200]
                rows[start : start + 200] = [None] * len(batch)
                prefetch_related_objects(
                    [row["application"] for row in batch],
                    "answers",
                    "service_selections__option__field",
                    "fee_locks__field",
                    "template__form_fields",
                )
                yield from batch

        return columns, stream_sorted_rows(), selections, None
    if compact:
        visible_rows = (
            rows if page is not None else Paginator(rows, 10).get_page(params.get("p"))
        )
        prefetch_related_objects(
            [row["application"] for row in visible_rows],
            "answers",
            "service_selections__option__field",
            "fee_locks__field",
            "template__form_fields",
        )
    if page is not None:
        page.object_list = rows
    return columns, rows, selections, page
