import importlib
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.models.deletion import ProtectedError
from django.urls import reverse
from django.utils import timezone

from applications.models import Application, FormField
from content.blocks import serialize_blocks, validate_blocks
from content.models import ContentFile, Page, PageBlock, PageVersion
from content.views import page_view
from festivals.models import Festival, OrganizerTeam


@pytest.mark.django_db
@pytest.mark.parametrize(
    "kind,key",
    [("image", "file_id"), ("festival", "file_id"), ("festival", "festival_id")],
)
@pytest.mark.parametrize(
    "invalid",
    [
        True,
        False,
        1.9,
        1.0,
        0,
        -1,
        "0",
        "-1",
        "1.0",
        " 1",
        "١",
        2**63,
        str(2**63),
        "9" * 5000,
        [],
        {},
    ],
)
def test_block_identifiers_reject_invalid_types_and_ranges(kind, key, invalid):
    with pytest.raises(ValidationError, match="Блок 2"):
        validate_blocks([{"kind": "text"}, {"kind": kind, key: invalid}])


@pytest.mark.django_db
def test_block_identifiers_accept_editor_strings_and_optional_blanks():
    asset = ContentFile.objects.create(
        name="poster", original_name="poster.png", file="poster.png"
    )
    festival = Festival.objects.create(name="Фестиваль")
    for file_id, festival_id in (
        (asset.pk, festival.pk),
        (str(asset.pk), str(festival.pk)),
    ):
        block = validate_blocks(
            [{"kind": "festival", "file_id": file_id, "festival_id": festival_id}]
        )[0]
        assert (block["file_id"], block["festival_id"]) == (asset.pk, festival.pk)
    for blank in (None, ""):
        block = validate_blocks(
            [{"kind": "festival", "file_id": blank, "festival_id": blank}]
        )[0]
        assert block["file_id"] is None and block["festival_id"] is None


def test_block_validation_does_not_hide_unexpected_errors(monkeypatch):
    def broken(*args, **kwargs):
        raise TypeError("Ошибка разработчика")

    monkeypatch.setattr("content.blocks.HTML_CLEANER", SimpleNamespace(clean=broken))
    with pytest.raises(TypeError, match="Ошибка разработчика"):
        validate_blocks([{"kind": "text", "text": "Текст"}])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "key,invalid",
    [
        ("file_id", True),
        ("festival_id", 1.9),
        ("file_id", "9" * 5000),
        ("festival_id", 2**63),
    ],
)
def test_invalid_identifiers_are_reported_by_preview_and_save(
    client, admin_user, key, invalid
):
    client.force_login(admin_user)
    blocks = json.dumps(
        [{"kind": "text", "text": "Хорошо"}, {"kind": "festival", key: invalid}]
    )
    preview = client.post(
        reverse("admin:content_page_preview"), {"title": "Тест", "blocks": blocks}
    )
    assert preview.status_code == 400 and "Блок 2." in preview.text
    response = client.post(
        reverse("admin:content_page_add"),
        {"slug": "invalid-id", "title": "Тест", "blocks": blocks, "_save": "1"},
    )
    assert response.status_code == 200 and "Блок 2." in response.text
    assert not Page.objects.filter(slug="invalid-id").exists()


@pytest.mark.django_db
def test_image_height_is_validated_and_kept_in_published_version(
    client, settings, tmp_path
):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="image.png",
        original_name="image.png",
        file=SimpleUploadedFile("image.png", b"image"),
    )
    data = {"kind": "image", "file_id": asset.pk, "image_height": "320"}
    block_data = validate_blocks([data])[0]
    assert block_data["image_height"] == 320
    for invalid in ("0", "-2", "10001", "1.5", "²", "9" * 5000):
        with pytest.raises(ValidationError):
            validate_blocks([{**data, "image_height": invalid}])
    page = Page.objects.create(slug="image-height", published_slug="image-height")
    published = PageVersion.objects.create(
        page=page, state="published", title="Изображение"
    )
    draft = PageVersion.objects.create(page=page, state="draft", title="Изображение")
    PageBlock.objects.create(version=published, position=0, **block_data)
    PageBlock.objects.create(
        version=draft, position=0, **validate_blocks([{**data, "image_height": 600}])[0]
    )
    assert serialize_blocks(draft)[0]["image_height"] == 600
    html = client.get(reverse("content_page", args=[page.slug])).content.decode()
    assert 'height="320"' in html
    assert 'height="600"' not in html


@pytest.mark.django_db
def test_download_block_shows_real_file_size_and_extension(client, settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="rules.pdf",
        original_name="rules.pdf",
        file=SimpleUploadedFile("rules.pdf", b"x" * 1024),
    )
    page = Page.objects.create(slug="download", published_slug="download")
    version = PageVersion.objects.create(page=page, state="published", title="Файлы")
    PageBlock.objects.create(version=version, position=0, kind="file", file=asset)
    response = client.get(reverse("content_page", args=[page.slug]))
    assert response.context["blocks"][0].file_size == 1024
    assert response.context["blocks"][0].file_type == "PDF"
    assert (
        reverse("content_file", args=[asset.pk]) + "?download=1"
        in response.content.decode()
    )


@pytest.mark.django_db
def test_stable_file_url_follows_published_blocks_and_access(
    client, admin_user, settings, tmp_path
):
    from django.db import transaction

    from content.blocks import replace_blocks

    settings.CONTENT_MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="document",
        original_name="document.png",
        file=SimpleUploadedFile("document.png", b"image data"),
    )
    page = Page.objects.create(slug="files", published_slug="files")
    version = PageVersion.objects.create(page=page, state="published", title="Файлы")
    PageBlock.objects.create(version=version, position=0, kind="image", file=asset)
    url = reverse("content_file", args=[asset.pk])
    assert url in client.get(reverse("content_page", args=[page.slug])).text
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
    response.close()
    assert client.post(url).status_code == 405

    with transaction.atomic():
        replace_blocks(
            version, [{"kind": "image", "file_id": asset.pk, "visible": True}]
        )
    assert client.get(url).status_code == 200
    version.login_required = True
    version.save(update_fields=["login_required"])
    assert client.get(url).status_code == 302
    client.force_login(admin_user)
    assert client.get(url).status_code == 200

    other = Page.objects.create(slug="public-file", published_slug="public-file")
    other_version = PageVersion.objects.create(
        page=other, state="published", title="Открытая"
    )
    PageBlock.objects.create(version=other_version, position=0, kind="file", file=asset)
    client.logout()
    public = client.get(url + "?download=1")
    assert public.status_code == 200
    assert public["Content-Disposition"].startswith("attachment;")
    public.close()
    other_version.blocks.update(visible=False)
    assert client.get(url).status_code == 302
    version.blocks.update(visible=False)
    assert client.get(url).status_code == 404
    PageBlock.objects.create(
        version=PageVersion.objects.create(page=other, state="draft", title="Черновик"),
        position=0,
        kind="file",
        file=asset,
    )
    client.force_login(admin_user)
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_stable_poster_respects_festival_visibility(
    client, settings, tmp_path, django_user_model
):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    team = OrganizerTeam.objects.get(is_test=True)
    festival = Festival.objects.create(
        name="Скрытый фестиваль",
        team=team,
        status="open",
        published_at=timezone.now(),
        start_date=timezone.localdate() + timedelta(days=1),
        end_date=timezone.localdate() + timedelta(days=2),
    )
    asset = ContentFile.objects.create(
        name="poster",
        original_name="poster.png",
        file=SimpleUploadedFile("poster.png", b"image data"),
    )
    page = Page.objects.create(slug="poster-test", published_slug="poster-test")
    version = PageVersion.objects.create(page=page, state="published", title="Афиша")
    PageBlock.objects.create(
        version=version, position=0, kind="festival", festival=festival, file=asset
    )
    url = reverse("content_file", args=[asset.pk])
    assert client.get(url).status_code == 404
    member = django_user_model.objects.create_user("poster-member@example.invalid")
    member.groups.add(team.group)
    client.force_login(member)
    assert client.get(url).status_code == 200
    festival.status = "draft"
    festival.save(update_fields=["status"])
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_festival_poster_content_and_image_follow_publication_and_visibility(
    client, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    today = timezone.localdate()
    festival = Festival.objects.create(
        name="Фестиваль",
        team=OrganizerTeam.objects.get(is_site=True),
        status="open",
        published_at=timezone.now(),
        start_date=today + timedelta(days=10),
        end_date=today + timedelta(days=11),
    )
    FormField.objects.create(festival=festival, field_type="text", label="Имя")
    asset = ContentFile.objects.create(
        name="Афиша",
        original_name="poster.png",
        file=SimpleUploadedFile("poster.png", b"poster"),
    )
    data = validate_blocks(
        [
            {
                "kind": "festival",
                "festival_id": festival.pk,
                "file_id": asset.pk,
                "title": "Заголовок",
                "text": '<p><a href="/info/rules/">Правила</a><script>bad()</script></p>',
            }
        ]
    )[0]
    assert validate_blocks([{"kind": "festival", "file_id": ""}])[0]["file_id"] is None
    page = Page.objects.create(slug="poster", published_slug="poster")
    version = PageVersion.objects.create(page=page, state="published", title="Страница")
    block = PageBlock.objects.create(version=version, position=0, **data)
    html = client.get(reverse("content_page", args=["poster"])).content.decode()
    assert "Заголовок" in html and 'href="/info/rules/"' in html
    assert "<script>bad()" not in html
    file_url = reverse("content_page_file", args=[page.pk, block.pk])
    stable_url = reverse("content_file", args=[asset.pk])
    assert client.get(file_url).status_code == 200
    assert stable_url in html and client.get(stable_url).status_code == 200
    block.text = (
        '<p>Описание</p><p><a href="/info/map/">Карта</a> '
        '<a href="/account/applications/new/">Заполнить анкету</a> '
        '<a href="/info/rules/">Правила участия</a></p>'
    )
    block.save(update_fields=["text"])
    html = client.get(reverse("content_page", args=["poster"])).content.decode()
    assert html.count("Заполнить анкету") == 2
    assert f"{reverse('applications:new')}?festival={festival.pk}" in html
    assert 'href="/info/map/"' in html and 'href="/info/rules/"' in html
    block.refresh_from_db()
    assert 'href="/account/applications/new/"' in block.text
    festival.status = "draft"
    festival.save(update_fields=["status"])
    assert client.get(file_url).status_code == 404
    assert client.get(stable_url).status_code == 404


@pytest.mark.django_db
def test_page_list_search_and_sort_by_displayed_title_and_address(client, admin_user):
    first = Page.objects.create(slug="z-draft", published_slug="a-public")
    second = Page.objects.create(slug="b-draft")
    PageVersion.objects.create(page=first, state="draft", title="Альфа")
    PageVersion.objects.create(page=first, state="published", title="Старое имя")
    PageVersion.objects.create(page=second, state="draft", title="Бета")
    client.force_login(admin_user)
    url = reverse("admin:content_page_changelist")

    def ids(params):
        return [
            page.pk
            for page in client.get(url, params).context["cl"].result_list
            if page.pk in (first.pk, second.pk)
        ]

    assert ids({"q": "Альфа"}) == [first.pk]
    assert ids({"q": "/info/a-public/"}) == [first.pk]
    assert ids({"q": "Старое имя"}) == []
    assert ids({"o": "0"}) == [first.pk, second.pk]
    assert ids({"o": "-0"}) == [second.pk, first.pk]
    assert ids({"o": "1"}) == [first.pk, second.pk]
    assert ids({"o": "2"}) == [second.pk, first.pk]


@pytest.mark.django_db
def test_markdown_migration_converts_both_page_versions():
    page = Page.objects.create(slug="migration-example")
    for state in ("draft", "published"):
        version = PageVersion.objects.create(page=page, state=state, title="Тест")
        PageBlock.objects.create(
            version=version,
            position=0,
            kind="text",
            text="**Текст** [ссылка](https://example.com)",
        )

    migration = importlib.import_module(
        "content.migrations.0005_convert_markdown_to_html"
    )
    migration.convert_text_blocks(apps, SimpleNamespace(connection=connection))

    for block in PageBlock.objects.filter(version__page=page):
        assert "<strong>Текст</strong>" in block.text
        assert '<a href="https://example.com">ссылка</a>' in block.text


@pytest.mark.django_db
def test_page_blocks_preserve_published_version_and_sanitize_html(client, organizer):
    client.force_login(organizer)
    preview = client.post(
        reverse("admin:content_page_preview"),
        {
            "title": "Предпросмотр",
            "preview_is_home": "1",
            "blocks": json.dumps(
                [{"kind": "text", "text": "<strong>Без сохранения</strong>"}]
            ),
        },
    )
    assert "<strong>Без сохранения</strong>" in preview.content.decode()
    assert "content-page--home" in preview.content.decode()
    assert not Page.objects.filter(slug="blocks").exists()
    url = reverse("admin:content_page_add")
    blocks = [
        {
            "kind": "text",
            "title": "Блок",
            "visible": True,
            "text": '<strong>Текст</strong> <script>alert(1)</script><a href="javascript:alert(1)" onclick="alert(2)">ссылка</a>',
        }
    ]
    response = client.post(
        url,
        {
            "slug": "blocks",
            "title": "Страница",
            "blocks": json.dumps(blocks),
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    page = Page.objects.get(slug="blocks")
    html = client.get(reverse("content_page", args=["blocks"])).content.decode()
    assert "<strong>Текст</strong>" in html
    assert "<script>alert(1)</script>" not in html
    assert "javascript:alert" not in html
    assert "onclick=" not in html
    blocks[0]["text"] = "Новый текст"
    change = reverse("admin:content_page_change", args=[page.pk])
    response = client.post(
        change,
        {
            "slug": "blocks",
            "title": "Страница",
            "version_revision": page.revision,
            "blocks": json.dumps(blocks),
            "_save": "1",
        },
    )
    assert response.status_code == 302
    assert (
        "Новый текст"
        not in client.get(reverse("content_page", args=["blocks"])).content.decode()
    )
    page.refresh_from_db()
    assert "Есть неопубликованные изменения" in client.get(change).content.decode()
    response = client.post(
        change, {"version_revision": page.revision, "_discard_changes": "1"}
    )
    assert response.status_code == 302
    restored = page.versions.get(state="draft").blocks.get().text
    assert "<strong>Текст</strong>" in restored
    assert "<script>" not in restored
    assert "javascript:" not in restored


@pytest.mark.django_db
def test_draft_save_stays_in_editor_and_preview_uses_draft_blocks(client, organizer):
    client.force_login(organizer)
    blocks = [{"kind": "text", "text": "Текст черновика", "visible": True}]
    response = client.post(
        reverse("admin:content_page_add"),
        {
            "slug": "draft-preview",
            "title": "Черновик",
            "blocks": json.dumps(blocks),
            "_save": "1",
        },
    )
    page = Page.objects.get(slug="draft-preview")
    change = reverse("admin:content_page_change", args=[page.pk])
    assert response.url == change
    editor_response = client.get(change)
    assert b"data-page-text-widget" in editor_response.content
    assert b"<trix-editor" in editor_response.content
    form = editor_response.context["adminform"].form
    response = client.post(
        reverse("admin:content_page_preview"),
        {"title": "Черновик", "blocks": form["blocks"].value()},
    )
    assert "Текст черновика" in response.content.decode()
    assert not page.versions.filter(state="published").exists()
    response = client.post(
        change,
        {
            "slug": page.slug,
            "title": "Черновик",
            "blocks": form["blocks"].value(),
            "version_revision": page.revision,
            "_save": "1",
        },
    )
    assert response.url == change


@pytest.mark.django_db
def test_published_file_access_follows_page_and_file_is_protected(
    client, organizer, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="Правила",
        original_name="rules.txt",
        file=SimpleUploadedFile("rules.txt", b"rules"),
    )
    blocks = [{"kind": "file", "title": "", "visible": True, "file_id": asset.pk}]
    client.force_login(organizer)
    organizer.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="content", codename="view_contentfile"
        )
    )
    organizer = type(organizer).objects.get(pk=organizer.pk)
    client.force_login(organizer)
    response = client.post(
        reverse("admin:content_page_add"),
        {
            "slug": "rules-file",
            "title": "Правила",
            "login_required": "on",
            "blocks": json.dumps(blocks),
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    page = Page.objects.get(slug="rules-file")
    block = page.versions.get(state="published").blocks.get()
    file_url = reverse("content_page_file", args=[page.pk, block.pk])
    page_url = reverse("content_page", args=[page.slug])
    assert client.get(page_url).status_code == 200
    assert client.get(file_url).status_code == 200
    with pytest.raises(ProtectedError):
        asset.delete()
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {
            "slug": page.slug,
            "title": "Правила",
            "version_revision": page.revision,
            "blocks": "[]",
            "_save": "1",
        },
    )
    assert response.status_code == 302
    page.refresh_from_db()
    with pytest.raises(ProtectedError):
        asset.delete()
    client.logout()
    assert client.get(page_url).status_code == 302
    assert client.get(file_url).status_code == 302
    assert (
        client.get(
            reverse("content_page_file", args=[page.pk, block.pk + 10000])
        ).status_code
        == 404
    )
    client.force_login(organizer)
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {"version_revision": page.revision, "_unpublish": "1"},
    )
    assert response.status_code == 302
    assert client.get(file_url).status_code == 404
    asset.delete()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("count", "participant_word"),
    [(1, "участником"), (2, "участниками"), (11, "участниками"), (21, "участником")],
)
def test_festival_card_displays_only_active_count_and_hides_drafts(
    client, organizer, count, participant_word
):
    today = timezone.now().date()
    festival = Festival.objects.create(
        team=OrganizerTeam.objects.get(is_site=True),
        name="Тест фестиваля",
        status="open",
        published_at=timezone.now(),
        start_date=today + timedelta(days=30),
        end_date=today + timedelta(days=31),
    )
    Application.objects.create(owner=organizer, festival=festival, status="active")
    client.force_login(organizer)
    response = client.post(
        reverse("admin:content_page_add"),
        {
            "slug": "event-card",
            "title": "Фестиваль",
            "blocks": json.dumps([{"kind": "festival", "festival_id": festival.pk}]),
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    url = reverse("content_page", args=["event-card"])
    assert "Активных анкет: 1" in client.get(url).content.decode()
    Application.objects.bulk_create(
        [
            Application(
                owner=organizer,
                festival=festival,
                template=festival.application_templates.first(),
                status="archived",
            )
            for _ in range(count)
        ]
    )
    festival.status = "archived"
    festival.save(update_fields=["status"])
    html = client.get(url).content.decode()
    assert "Фестиваль завершён" in html
    assert "status-badge--neutral" in html
    assert f"Фестиваль прошёл с {count} {participant_word}" in html
    assert "Заполнить анкету" not in html
    festival.status = "draft"
    festival.save(update_fields=["status"])
    assert "Тест фестиваля" not in client.get(url).content.decode()


@pytest.mark.django_db
def test_festival_card_uses_effective_archive_and_preserves_other_blocks(
    client, organizer, django_user_model
):
    today = timezone.localdate()
    festival = Festival.objects.create(
        team=OrganizerTeam.objects.get(is_site=True),
        name="Проверочный фестиваль",
        status="open",
        published_at=timezone.now(),
        start_date=today + timedelta(days=10),
        end_date=today + timedelta(days=11),
    )
    other = Festival.objects.create(name="Другой фестиваль", team=festival.team)
    another_user = django_user_model.objects.create_user("other-card@example.invalid")
    Application.objects.create(owner=organizer, festival=festival, status="active")
    Application.objects.create(
        owner=another_user, festival=festival, status="withdrawn"
    )
    Application.objects.create(owner=organizer, festival=other, status="active")
    page = Page.objects.create(slug="card-check", published_slug="card-check")
    version = PageVersion.objects.create(page=page, state="published", title="Страница")
    block = PageBlock.objects.create(
        version=version,
        position=0,
        kind="festival",
        festival=festival,
        count_template=festival.application_templates.get(),
    )
    PageBlock.objects.create(
        version=version, position=1, kind="text", text="<p>Другое содержимое</p>"
    )
    url = reverse("content_page", args=[page.slug])
    assert "Активных анкет: 1" in client.get(url).content.decode()

    Festival.objects.filter(pk=festival.pk).update(
        start_date=today - timedelta(days=2), end_date=today - timedelta(days=1)
    )
    html = client.get(url).content.decode()
    assert "Фестиваль завершён" in html
    assert "Фестиваль прошёл без участников" in html
    assert (
        Application.objects.get(owner=organizer, festival=festival).status == "active"
    )

    block.festival = None
    block.save(update_fields=["festival"])
    html = client.get(url).content.decode()
    assert "Проверочный фестиваль" not in html
    assert "Другое содержимое" in html


@pytest.mark.django_db
def test_festival_card_application_link_follows_availability(client, organizer):
    today = timezone.localdate()
    festival = Festival.objects.create(
        team=OrganizerTeam.objects.get(is_site=True),
        name="Фестиваль",
        status="open",
        published_at=timezone.now(),
        start_date=today + timedelta(days=10),
        end_date=today + timedelta(days=11),
    )
    page = Page.objects.create(slug="available", published_slug="available")
    version = PageVersion.objects.create(page=page, state="published", title="Афиша")
    PageBlock.objects.create(
        version=version, position=0, kind="festival", festival=festival
    )
    url = reverse("content_page", args=[page.slug])
    assert "Заполнить анкету" not in client.get(url).content.decode()
    FormField.objects.create(festival=festival, field_type="text", label="Имя")
    for user in (None, organizer):
        if user:
            client.force_login(user)
        html = client.get(url).content.decode()
        assert f"?festival={festival.pk}" in html
        assert "Заполнить анкету" in html
    festival.start_date = today
    festival.save(update_fields=["start_date"])
    html = client.get(url).content.decode()
    assert "Заполнить анкету" not in html
    assert "status-badge--info" in html


@pytest.mark.django_db
def test_copy_blocks_requires_page_change_permission(
    client, organizer, django_user_model
):
    page = Page.objects.create(slug="copy-source")
    draft = PageVersion.objects.create(page=page, state="draft", title="Источник")
    PageBlock.objects.create(version=draft, position=0, kind="text", text="Содержимое")
    url = reverse("admin:content_page_copy_blocks", args=[page.pk])
    staff = django_user_model.objects.create_user(
        email="page-no-access@example.invalid", is_staff=True
    )
    client.force_login(staff)
    assert client.get(url).status_code == 403
    client.force_login(organizer)
    assert client.get(url).json()["blocks"][0]["text"] == "Содержимое"
    assert draft.blocks.count() == 1


@pytest.mark.django_db
def test_invalid_block_reports_position_without_saving(client, organizer):
    client.force_login(organizer)
    blocks = [{"kind": "text", "text": "Хорошо"}, {"kind": "image", "file_id": None}]
    response = client.post(
        reverse("admin:content_page_add"),
        {
            "slug": "invalid-blocks",
            "title": "Тест",
            "blocks": json.dumps(blocks),
            "_save": "1",
        },
    )
    assert response.status_code == 200
    assert "Блок 2." in response.content.decode()
    assert not Page.objects.filter(slug="invalid-blocks").exists()


@pytest.fixture(autouse=True)
def site_setup(db):
    Page.objects.get_or_create(is_home=True, defaults={"slug": "home"})
    group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
    group.permissions.add(
        *Permission.objects.filter(
            content_type__app_label="content", content_type__model="page"
        )
    )


@pytest.fixture
def organizer(db, django_user_model):
    user = django_user_model.objects.create_user(
        email="content-organizer@example.invalid", password="example-password"
    )
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    user.groups.add(Group.objects.get(name="Организаторы РИ-фест"))
    return user


@pytest.mark.django_db
def test_publication_keeps_draft_private_and_requires_login(client, organizer):
    client.force_login(organizer)
    add = reverse("admin:content_page_add")
    response = client.post(
        add,
        {"slug": "lodging", "title": "Размещение", "_save": "Сохранить"},
    )
    assert response.status_code == 302
    page = Page.objects.get(slug="lodging")
    url = reverse("content_page", args=["lodging"])
    assert client.get(url).status_code == 404
    change = reverse("admin:content_page_change", args=[page.pk])
    response = client.post(
        change,
        {
            "title": "Для участников",
            "slug": "lodging",
            "login_required": "on",
            "version_revision": page.revision,
            "_publish": "Опубликовать",
        },
    )
    assert response.status_code == 302
    page.refresh_from_db()
    response = client.post(
        change,
        {
            "title": "Новый черновик",
            "slug": "lodging",
            "version_revision": page.revision,
            "_save": "Сохранить",
        },
    )
    assert response.status_code == 302
    client.logout()
    assert client.get(url).status_code == 302
    client.force_login(organizer)
    assert "Для участников" in client.get(url).content.decode()
    assert "Новый черновик" not in client.get(url).content.decode()


@pytest.mark.django_db
def test_stale_save_does_not_replace_draft_or_published(client, organizer):
    page = Page.objects.create(slug="rules")
    PageVersion.objects.create(page=page, state="draft", title="Правила")
    client.force_login(organizer)
    change = reverse("admin:content_page_change", args=[page.pk])
    response = client.post(
        change,
        {
            "title": "Первая правка",
            "slug": "rules",
            "version_revision": 0,
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    response = client.post(
        change,
        {
            "title": "Устаревшая правка",
            "slug": "rules",
            "version_revision": 0,
            "_publish": "1",
        },
    )
    assert response.status_code == 200
    assert "Страница уже изменена" in response.content.decode()
    assert set(page.versions.values_list("title", flat=True)) == {"Первая правка"}


@pytest.mark.django_db
def test_publication_reads_version_and_blocks_in_one_query(
    rf, monkeypatch, django_assert_num_queries
):
    page = Page.objects.create(slug="rules", published_slug="rules")
    version = PageVersion.objects.create(page=page, state="published", title="Правила")
    PageBlock.objects.create(
        version=version, kind="text", position=0, text="Текст публикации"
    )
    request = rf.get(reverse("content_page", args=[page.slug]))
    request.user = AnonymousUser()
    monkeypatch.setattr(
        "content.views.render", lambda request, template, context: context
    )

    with django_assert_num_queries(1):
        context = page_view(request, slug=page.slug)
    assert context["version"] == version
    assert [block.rendered_text for block in context["blocks"]] == ["Текст публикации"]


@pytest.mark.django_db
def test_page_save_when_home_is_missing(client, admin_user):
    Page.objects.filter(is_home=True).update(is_home=False)
    client.force_login(admin_user)
    response = client.post(
        reverse("admin:content_page_add"),
        {"slug": "without-home", "title": "Страница", "_save": "1"},
    )
    assert response.status_code == 302
    assert Page.objects.filter(slug="without-home").exists()


@pytest.mark.django_db
def test_unpublished_home_remains_available(client):
    response = client.get(reverse("home"))
    assert response.status_code == 200
    assert "Сайт готовится к запуску" in response.content.decode()


@pytest.mark.django_db
def test_staff_without_page_permission_cannot_publish(client, django_user_model):
    user = django_user_model.objects.create_user(
        email="other-staff@example.invalid",
        password="example-password",
        is_staff=True,
    )
    page = Page.objects.create(slug="private")
    PageVersion.objects.create(page=page, state="draft", title="Черновик")
    client.force_login(user)
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {"title": "Чужая правка", "version_revision": 0, "_publish": "1"},
    )
    assert response.status_code == 403
    assert not page.versions.filter(state="published").exists()


@pytest.mark.django_db
def test_home_cannot_be_deleted_through_admin(client, organizer):
    client.force_login(organizer)
    page = Page.objects.get(is_home=True)
    response = client.post(reverse("admin:content_page_delete", args=[page.pk]))
    assert response.status_code == 403
    assert Page.objects.filter(pk=page.pk).exists()


@pytest.mark.django_db
def test_page_delete_dialog_deletes_page_and_protects_home(client, admin_user):
    client.force_login(admin_user)
    home = Page.objects.get(is_home=True)
    assert (
        client.get(
            reverse("admin:content_page_delete_dialog", args=[home.pk])
        ).status_code
        == 403
    )
    page = Page.objects.create(slug="delete-page")
    PageVersion.objects.create(page=page, state="draft", title="Удаляемая страница")
    url = reverse("admin:content_page_delete_dialog", args=[page.pk])
    assert "Удаляемая страница" in client.get(url).content.decode()
    response = client.post(url, {"_form_submitted": "on"})
    assert response["HX-Redirect"]
    assert not Page.objects.filter(pk=page.pk).exists()


@pytest.mark.django_db
def test_edit_address_and_discard_then_publish_and_unpublish(client, organizer):
    client.force_login(organizer)
    response = client.post(
        reverse("admin:content_page_add"),
        {"slug": "before", "title": "До", "_publish": "1"},
    )
    assert response.status_code == 302
    page = Page.objects.get(slug="before")
    change = reverse("admin:content_page_change", args=[page.pk])
    old_url = reverse("content_page", args=["before"])
    new_url = reverse("content_page", args=["after"])
    assert "До" in client.get(old_url).content.decode()

    response = client.post(
        change,
        {
            "slug": "after",
            "title": "После",
            "login_required": "on",
            "version_revision": page.revision,
            "_save": "1",
        },
    )
    assert response.status_code == 302
    page.refresh_from_db()
    assert "До" in client.get(old_url).content.decode()
    assert client.get(new_url).status_code == 404
    assert "Есть неопубликованные изменения" in client.get(change).content.decode()
    listing = client.get(reverse("admin:content_page_changelist")).content.decode()
    assert "/info/before/" in listing
    assert "/info/after/" not in listing

    response = client.post(
        change, {"version_revision": page.revision, "_discard_changes": "1"}
    )
    assert response.status_code == 302
    page.refresh_from_db()
    assert page.slug == "before"
    assert page.versions.get(state="draft").title == "До"
    assert not page.versions.get(state="draft").login_required

    response = client.post(
        change,
        {
            "slug": "after",
            "title": "После",
            "login_required": "on",
            "version_revision": page.revision,
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    page.refresh_from_db()
    assert client.get(old_url).status_code == 404
    assert "После" in client.get(new_url).content.decode()
    client.logout()
    assert client.get(new_url).status_code == 302
    client.force_login(organizer)
    response = client.post(
        change, {"version_revision": page.revision, "_unpublish": "1"}
    )
    assert response.status_code == 302
    assert client.get(new_url).status_code == 404
    assert page.versions.get(state="draft").title == "После"


@pytest.mark.django_db
def test_published_address_cannot_be_taken_by_another_draft(client, organizer):
    client.force_login(organizer)
    add = reverse("admin:content_page_add")
    client.post(add, {"slug": "in-use", "title": "Первая", "_publish": "1"})
    page = Page.objects.get(slug="in-use")
    client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {"slug": "changed", "title": "Первая", "version_revision": page.revision},
    )
    response = client.post(add, {"slug": "in-use", "title": "Вторая", "_publish": "1"})
    assert response.status_code == 200
    assert (
        "Этот адрес используется опубликованной страницей" in response.content.decode()
    )
    assert Page.objects.count() == 2


@pytest.mark.django_db
def test_stale_unpublish_does_not_hide_page(client, organizer):
    client.force_login(organizer)
    client.post(
        reverse("admin:content_page_add"),
        {"slug": "stable", "title": "Страница", "_publish": "1"},
    )
    page = Page.objects.get(slug="stable")
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {"version_revision": page.revision - 1, "_unpublish": "1"},
    )
    assert response.status_code == 302
    assert client.get(reverse("content_page", args=["stable"])).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["_unpublish", "_discard_changes"])
def test_publication_actions_require_permission_and_csrf(
    client, organizer, django_user_model, action
):
    client.force_login(organizer)
    client.post(
        reverse("admin:content_page_add"),
        {"slug": "protected", "title": "Защита", "_publish": "1"},
    )
    page = Page.objects.get(slug="protected")
    url = reverse("admin:content_page_change", args=[page.pk])
    csrf_client = client.__class__(enforce_csrf_checks=True)
    csrf_client.force_login(organizer)
    assert (
        csrf_client.post(
            url, {"version_revision": page.revision, action: "1"}
        ).status_code
        == 403
    )

    staff = django_user_model.objects.create_user(
        email="other@example.invalid", password="example-password", is_staff=True
    )
    client.force_login(staff)
    assert (
        client.post(url, {"version_revision": page.revision, action: "1"}).status_code
        == 403
    )
    assert PageVersion.objects.filter(page=page, state="published").exists()


@pytest.mark.django_db
def test_publication_actions_reflect_saved_changes(client, organizer):
    client.force_login(organizer)
    client.post(
        reverse("admin:content_page_add"),
        {"slug": "example", "title": "Пример", "_publish": "1"},
    )
    page = Page.objects.get(slug="example")
    url = reverse("admin:content_page_change", args=[page.pk])
    html = client.get(url).content.decode()
    assert 'name="_discard_changes"' not in html
    assert 'name="_unpublish"' in html
    assert html.index('name="_unpublish"') < html.index('id="page_form"')
    assert "Сохранить без публикации" in html

    client.post(
        url,
        {
            "slug": page.slug,
            "title": "Изменённый пример",
            "version_revision": page.revision,
            "_save": "1",
        },
    )
    assert 'name="_discard_changes"' in client.get(url).content.decode()

    page.refresh_from_db()
    client.post(url, {"version_revision": page.revision, "_discard_changes": "1"})
    assert 'name="_discard_changes"' not in client.get(url).content.decode()
