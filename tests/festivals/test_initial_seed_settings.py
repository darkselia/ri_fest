from io import StringIO
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from content.blocks import serialize_blocks
from content.email import site_email_context
from content.models import (
    ContentFile,
    Page,
    PageBlock,
    PageVersion,
    SiteLink,
    SiteSettings,
)
from festivals.models import Festival

pytestmark = pytest.mark.django_db


def run_seed(**options):
    return call_command("seed_festival_2027", stdout=StringIO(), **options)


@pytest.mark.parametrize("answer", ["", "нет", "yes", "отмена"])
def test_cancel_does_not_create_any_data_or_files(
    settings, tmp_path, monkeypatch, answer
):
    settings.MEDIA_ROOT = tmp_path
    site = SiteSettings.objects.get(pk=1)
    before = [
        list(model.objects.order_by("pk").values())
        for model in (SiteSettings, SiteLink, Page, PageVersion, ContentFile, Festival)
    ]
    prompt = Mock(return_value=answer)
    monkeypatch.setattr("builtins.input", prompt)
    with pytest.raises(CommandError, match="отменено"):
        run_seed(apply=True)
    prompt.assert_called_once()
    assert [
        list(model.objects.order_by("pk").values())
        for model in (SiteSettings, SiteLink, Page, PageVersion, ContentFile, Festival)
    ] == before
    assert not list(tmp_path.rglob("*"))
    assert SiteSettings.objects.get(pk=1).name == site.name


@pytest.mark.parametrize("failure", [EOFError, KeyboardInterrupt])
def test_input_unavailable_cancels_seed(monkeypatch, failure):
    monkeypatch.setattr("builtins.input", Mock(side_effect=failure))
    with pytest.raises(CommandError, match="отменено"):
        run_seed(apply=True)
    assert not Festival.objects.exists()


@pytest.mark.parametrize(
    "change", ["name", "order", "hidden", "placement", "duplicate", "page", "image"]
)
def test_existing_settings_require_explicit_overwrite(
    settings, tmp_path, monkeypatch, change
):
    settings.MEDIA_ROOT = tmp_path
    site = SiteSettings.objects.get(pk=1)
    link = site.links.first()
    if change == "name":
        site.name = "Настроенное имя"
        site.save()
    elif change == "image":
        image = ContentFile.objects.create(
            name="old.png", original_name="old.png", file="old.png"
        )
        site.logo = image
        site.favicon = image
        site.save()
    elif change == "duplicate":
        link.pk = None
        link.save()
    elif change == "page":
        link.page = Page.objects.create(slug="custom-page")
        link.url = ""
        link.save()
    else:
        if change == "order":
            link.position = 99
        elif change == "hidden":
            link.visible = False
        else:
            link.placement = "header"
        link.save()
    prompt = Mock(return_value="перезаписать")
    monkeypatch.setattr("builtins.input", prompt)
    run_seed(apply=True)
    prompt.assert_called_once()
    site.refresh_from_db()
    assert site.name == "РИ-фест" and site.logo_id and site.favicon_id is None
    assert site.title == "Сибирский фестиваль ролевых игр"
    assert site.privacy_operator == "организаторы РИ-феста"
    assert site.links.filter(placement="header", page__isnull=False).exists()
    assert site.links.filter(placement="footer", page__isnull=False).exists()
    assert site.links.filter(visible=False).count() == 0
    assert not site.links.filter(position=99).exists()
    if change == "image":
        assert ContentFile.objects.filter(pk=image.pk).exists()
    assert Festival.objects.count() == 1


def test_missing_settings_initialize_without_question(settings, tmp_path, monkeypatch):
    settings.MEDIA_ROOT = tmp_path
    SiteSettings.objects.all().delete()
    prompt = Mock(side_effect=AssertionError("Unexpected question"))
    monkeypatch.setattr("builtins.input", prompt)
    run_seed(apply=True)
    prompt.assert_not_called()
    assert SiteSettings.objects.get(pk=1).logo_id


def test_seed_publishes_new_pages_and_preserves_existing_page(
    settings, tmp_path, monkeypatch, client
):
    settings.MEDIA_ROOT = tmp_path
    monkeypatch.setattr("builtins.input", Mock(return_value="перезаписать"))
    existing = Page.objects.create(slug="rules")
    PageVersion.objects.create(
        page=existing, state=PageVersion.State.DRAFT, title="Мои правила"
    )

    run_seed(apply=True)

    assert existing.versions.get().title == "Мои правила"
    assert existing.versions.get().state == PageVersion.State.DRAFT
    for page in Page.objects.exclude(pk=existing.pk):
        draft = page.versions.get(state=PageVersion.State.DRAFT)
        published = page.versions.get(state=PageVersion.State.PUBLISHED)
        assert (published.title, published.login_required) == (
            draft.title,
            draft.login_required,
        )
        assert serialize_blocks(published) == serialize_blocks(draft)
        if not page.is_home:
            assert page.published_slug == page.slug
    about = Page.objects.get(slug="about-festival")
    assert client.get(reverse("content_page", args=[about.slug])).status_code == 200
    assert Festival.objects.get().status == Festival.Status.DRAFT


def test_seed_uses_webp_logo_and_static_favicon(
    settings, tmp_path, monkeypatch, client
):
    settings.MEDIA_ROOT = tmp_path
    settings.SITE_URL = "https://example.invalid"
    monkeypatch.setattr("builtins.input", Mock(return_value="перезаписать"))
    run_seed(apply=True)
    site = SiteSettings.objects.get(pk=1)
    assert site.favicon_id is None
    context = site_email_context()
    path = reverse("site_image", args=["logo"])
    response = client.get(path)
    assert response.status_code == 200 and response["Content-Type"] == "image/webp"
    data = b"".join(response.streaming_content)
    assert (
        data == (settings.BASE_DIR / "static/brand/ri-fest-2027-logo.webp").read_bytes()
    )
    assert context["logo_url"] == "https://example.invalid" + path
    assert context["icon_url"] == context["logo_url"]
    assert 'href="/static/img/spark.svg"' in client.get(reverse("home")).text
    assert client.get(reverse("site_image", args=["favicon"])).status_code == 404
    names = set(
        PageBlock.objects.filter(file__isnull=False).values_list(
            "file__original_name", flat=True
        )
    )
    assert {
        "ri-fest-2027-logo.webp",
        "ri-fest-2027-cover.png",
        "test-table.xlsx",
    } <= names


@pytest.mark.parametrize("options", [{}, {"apply": True, "dry_run": True}])
def test_preview_does_not_ask_or_write(monkeypatch, options):
    prompt = Mock(side_effect=AssertionError("Unexpected question"))
    monkeypatch.setattr("builtins.input", prompt)
    run_seed(**options)
    prompt.assert_not_called()
    assert not Festival.objects.exists()
