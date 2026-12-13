import json
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Barrier

import pytest
from django.db import close_old_connections, connection, transaction
from django.test import Client
from django.urls import reverse

from content.models import ContentFile, ContentTableSheet, Page, PageBlock, PageVersion


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_parallel_publication_cannot_claim_same_address(django_user_model):
    if connection.vendor != "postgresql":
        pytest.skip("Requires isolated PostgreSQL")
    Page.objects.get_or_create(is_home=True, defaults={"slug": "home"})
    user = django_user_model.objects.create_superuser(
        email="pages-race@example.invalid", password="example-password"
    )
    pages = []
    for slug in ("first", "second"):
        page = Page.objects.create(slug=slug)
        PageVersion.objects.create(page=page, state="draft", title=slug)
        pages.append(page)
    barrier = Barrier(2)

    def publish(page):
        close_old_connections()
        client = Client()
        client.force_login(django_user_model.objects.get(pk=user.pk))
        barrier.wait(timeout=10)
        try:
            return client.post(
                reverse("admin:content_page_change", args=[page.pk]),
                {
                    "slug": "shared",
                    "title": page.slug,
                    "version_revision": 0,
                    "_publish": "1",
                },
            ).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(publish, pages))
    assert sorted(statuses) == [200, 302]
    assert Page.objects.filter(published_slug="shared").count() == 1
    assert PageVersion.objects.filter(state="published", page__in=pages).count() == 1


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_parallel_block_publication_rejects_stale_version(django_user_model):
    if connection.vendor != "postgresql":
        pytest.skip("Requires isolated PostgreSQL")
    Page.objects.get_or_create(is_home=True, defaults={"slug": "home"})
    user = django_user_model.objects.create_superuser(
        email="blocks-race@example.invalid", password="example-password"
    )
    page = Page.objects.create(slug="blocks-race")
    PageVersion.objects.create(page=page, state="draft", title="Тест")
    barrier = Barrier(2)

    def publish(text):
        close_old_connections()
        client = Client()
        client.force_login(django_user_model.objects.get(pk=user.pk))
        barrier.wait(timeout=10)
        try:
            return client.post(
                reverse("admin:content_page_change", args=[page.pk]),
                {
                    "slug": page.slug,
                    "title": text,
                    "version_revision": 0,
                    "blocks": json.dumps(
                        [{"kind": "text", "text": text, "visible": True}]
                    ),
                    "_publish": "1",
                },
            ).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(publish, ["Первый", "Второй"]))
    assert sorted(statuses) == [200, 302]
    draft = page.versions.get(state="draft")
    published = page.versions.get(state="published")
    assert (
        draft.title
        == published.title
        == draft.blocks.get().text
        == published.blocks.get().text
    )


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_unrelated_draft_save_does_not_wait_for_address_lock(django_user_model):
    user = django_user_model.objects.create_superuser(
        email="page-independent@example.invalid", password="example-password"
    )
    page = Page.objects.create(slug="independent")
    PageVersion.objects.create(page=page, state="draft", title="До")

    def save():
        close_old_connections()
        client = Client()
        client.force_login(django_user_model.objects.get(pk=user.pk))
        try:
            return client.post(
                reverse("admin:content_page_change", args=[page.pk]),
                {
                    "slug": page.slug,
                    "title": "После",
                    "version_revision": 0,
                    "_save": "1",
                },
            ).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [0x524946455354])
            future = pool.submit(save)
            try:
                status = future.result(timeout=8)
            except TimeoutError:
                status = None
        assert future.result(timeout=15) == 302
    assert status == 302


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_parallel_first_view_prepares_table_once(settings, tmp_path):
    from django.core.files.uploadedfile import SimpleUploadedFile

    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="table.csv",
        original_name="table.csv",
        file=SimpleUploadedFile("table.csv", b"a,b\n1,2"),
    )
    page = Page.objects.create(
        slug="table-first-view", published_slug="table-first-view"
    )
    version = PageVersion.objects.create(page=page, state="published", title="Таблица")
    PageBlock.objects.create(version=version, kind="table", position=0, file=asset)
    barrier = Barrier(2)

    def view(_):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return Client().get(reverse("content_page", args=[page.slug])).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(view, range(2))) == [200, 200]
    assert ContentTableSheet.objects.filter(file=asset).count() == 1
