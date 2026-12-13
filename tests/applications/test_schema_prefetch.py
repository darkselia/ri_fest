from decimal import Decimal

import pytest
from django.utils import timezone

from applications.models import (
    Application,
    ApplicationServiceSelection,
    FeePeriod,
    FormField,
    ServiceOption,
)
from applications.schema import export_schema
from billing.calculator import current_cost, selected_services
from billing.models import FeeLock
from festivals.models import Festival

pytestmark = pytest.mark.django_db


def test_schema_loads_missing_children_for_partially_prefetched_fields(
    cabinet, django_assert_num_queries
):
    _, _, festival, _, _, _ = cabinet
    for index in range(4):
        field = FormField.objects.create(
            festival=festival, field_type="service", label=f"Услуга {index}"
        )
        ServiceOption.objects.create(field=field, label="Вариант", price="100")
    festival = Festival.objects.prefetch_related("form_fields").get(pk=festival.pk)
    with django_assert_num_queries(3):
        rows = export_schema(festival)
    assert sum(len(row["services"]) for row in rows) == 5


def test_selected_services_load_missing_options_and_fields_in_batches(
    cabinet, django_assert_num_queries
):
    owner, _, festival, _, field, option = cabinet
    app = Application.objects.create(owner=owner, festival=festival)
    ApplicationServiceSelection.objects.create(application=app, option=option)
    for index in range(4):
        extra = ServiceOption.objects.create(
            field=field, label=f"Услуга {index}", price="100"
        )
        ApplicationServiceSelection.objects.create(application=app, option=extra)
    app = Application.objects.prefetch_related("service_selections").get(pk=app.pk)
    with django_assert_num_queries(2):
        services, fields = selected_services(app)
    assert len(services) == 5
    assert fields[str(field.pk)] == Decimal("3400.00")


def test_partial_fee_prefetch_loads_fields_and_periods_in_batches(
    cabinet, django_assert_num_queries
):
    owner, _, festival, _, _, _ = cabinet
    app = Application.objects.create(owner=owner, festival=festival)
    for index in range(4):
        field = FormField.objects.create(
            festival=festival, field_type="datefee", label=f"Взнос {index}"
        )
        FeePeriod.objects.create(field=field, amount="100")
        FeeLock.objects.create(
            application=app, field=field, amount="50", locked_at=timezone.now()
        )
    app = (
        Application.objects.select_related("festival")
        .prefetch_related("fee_locks", "festival__form_fields")
        .get(pk=app.pk)
    )
    with django_assert_num_queries(3):
        result = current_cost(app, at=timezone.now())
    assert Decimal(result["total"]) == Decimal("200.00")
