from io import BytesIO

import pytest
from django.core.paginator import Paginator
from django.http import QueryDict
from django.urls import reverse
from openpyxl import load_workbook

from applications.answer_table import prepare_answer_table
from applications.models import Application, ApplicationAnswer
from tests.applications.test_answer_table import (
    assert_complex_pagination_matches_archived_snapshots,
)

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_complex_pagination_with_archive_on_postgres(cabinet):
    assert_complex_pagination_matches_archived_snapshots(cabinet)


def test_database_pagination_preserves_rows_and_width_on_postgres(
    cabinet, client, django_user_model
):
    owner, _, festival, field, _, _ = cabinet
    apps = Application.objects.bulk_create(
        [
            Application(
                owner=owner,
                festival=festival,
                template=field.template,
                status="active",
                paid_amount="88888888.88" if index == 0 else "0",
            )
            for index in range(23)
        ]
    )
    ApplicationAnswer.objects.bulk_create(
        [
            ApplicationAnswer(application=app, field=field, value=f"Ответ {index}")
            for index, app in enumerate(apps)
        ]
    )
    staff = django_user_model.objects.create_superuser(
        "pagination026@example.invalid", "test-password"
    )
    client.force_login(staff)
    url = reverse("admin:applications_application_answers")
    _, rows, _, _ = prepare_answer_table(festival, QueryDict(""))
    expected = Paginator(rows, 10)
    widths = []
    for number in (1, 2, 3):
        response = client.get(url, {"festival": festival.pk, "p": number})
        assert response.status_code == 200
        page = response.context["page_obj"]
        assert page.paginator.count == 23
        assert [row["application"].pk for row in page] == [
            row["application"].pk for row in expected.page(number)
        ]
        widths.append(response.context["money_width"])
    assert len(set(widths)) == 1 and widths[0] > 100


def test_batched_xlsx_exports_include_all_rows_on_postgres(
    cabinet, client, django_user_model
):
    owner, _, festival, field, _, _ = cabinet
    apps = Application.objects.bulk_create(
        [
            Application(
                owner=owner, festival=festival, template=field.template, status="active"
            )
            for _ in range(205)
        ]
    )
    ApplicationAnswer.objects.bulk_create(
        [
            ApplicationAnswer(application=app, field=field, value=f"Ответ {index}")
            for index, app in enumerate(apps)
        ]
    )
    staff = django_user_model.objects.create_superuser(
        "exports034@example.invalid", "test-password"
    )
    client.force_login(staff)
    for route, params in (
        (
            "admin:applications_application_changelist",
            {"festival__id__exact": festival.pk},
        ),
        ("admin:applications_application_answers", {"festival": festival.pk}),
    ):
        response = client.get(reverse(route), {**params, "export": "all"})
        assert response.status_code == 200
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        try:
            assert sum(1 for _ in workbook.active.iter_rows()) == 206
        finally:
            workbook.close()
