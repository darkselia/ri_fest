import json
from io import BytesIO
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.urls import reverse
from openpyxl import Workbook

from content.blocks import serialize_blocks
from content.models import ContentFile, Page, PageBlock, PageVersion
from festivals.models import Festival, OrganizerTeam

pytestmark = pytest.mark.django_db


@pytest.fixture
def saved_page(client, django_user_model):
    site = OrganizerTeam.objects.get(is_site=True)
    group = Group.objects.create(name="Команда сохранённого фестиваля")
    team = OrganizerTeam.objects.create(group=group)
    user = django_user_model.objects.create_user("page-editor@example.invalid")
    user.groups.add(site.group, group)
    festival = Festival.objects.create(name="Сохранённый фестиваль", team=team)
    page = Page.objects.create(
        slug="permission-check", published_slug="permission-check", revision=4
    )
    draft = PageVersion.objects.create(page=page, state="draft", title="Черновик")
    PageBlock.objects.create(
        version=draft, position=0, kind="festival", festival=festival
    )
    published = PageVersion.objects.create(
        page=page, state="published", title="Прежняя публикация"
    )
    PageBlock.objects.create(
        version=published, position=0, kind="text", text="Прежний текст"
    )
    client.force_login(user)
    return user, group, page, draft, published


@pytest.mark.parametrize("action", ["_save", "_publish"])
@pytest.mark.parametrize("payload", ["missing", "empty", "whitespace", "json"])
@pytest.mark.parametrize("revoked", [False, True])
def test_equivalent_blocks_require_current_festival_access(
    client, saved_page, action, payload, revoked
):
    user, group, page, draft, published = saved_page
    draft_blocks = serialize_blocks(draft)
    published_blocks = serialize_blocks(published)
    if revoked:
        user.groups.remove(group)
    data = {
        "slug": page.slug,
        "title": "Новый заголовок",
        "version_revision": page.revision,
        action: "1",
    }
    if payload != "missing":
        data["blocks"] = {
            "empty": "",
            "whitespace": "   ",
            "json": json.dumps(draft_blocks),
        }[payload]
    response = client.post(reverse("admin:content_page_change", args=[page.pk]), data)
    assert response.status_code == (403 if revoked else 302)
    page.refresh_from_db()
    draft.refresh_from_db()
    published.refresh_from_db()
    if revoked:
        assert page.revision == 4
        assert page.slug == page.published_slug == "permission-check"
        assert draft.title == "Черновик"
        assert published.title == "Прежняя публикация"
        assert serialize_blocks(draft) == draft_blocks
        assert serialize_blocks(published) == published_blocks
    else:
        assert page.revision == 5
        assert draft.title == "Новый заголовок"
        assert serialize_blocks(draft) == draft_blocks
        assert serialize_blocks(published) == (
            draft_blocks if action == "_publish" else published_blocks
        )


def test_explicit_empty_array_does_not_reuse_unauthorized_draft(client, saved_page):
    user, group, page, draft, published = saved_page
    user.groups.remove(group)
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {
            "slug": page.slug,
            "title": "Без блоков",
            "version_revision": page.revision,
            "blocks": "[]",
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    assert not draft.blocks.exists()
    assert not published.blocks.exists()


@pytest.mark.parametrize("action", ["_save", "_publish"])
@pytest.mark.parametrize("payload", ["missing", "", "   "])
def test_saved_file_blocks_require_current_file_permission(
    client, saved_page, action, payload
):
    _, _, page, draft, published = saved_page
    asset = ContentFile.objects.create(
        name="Пример", original_name="example.txt", file="example.txt"
    )
    draft.blocks.all().delete()
    PageBlock.objects.create(version=draft, position=0, kind="file", file=asset)
    blocks = serialize_blocks(draft)
    site = OrganizerTeam.objects.get(is_site=True)
    site.group.permissions.remove(
        Permission.objects.get(
            content_type__app_label="content", codename="view_contentfile"
        )
    )
    data = {
        "slug": page.slug,
        "title": "Не сохранять",
        "version_revision": page.revision,
        action: "1",
    }
    if payload != "missing":
        data["blocks"] = payload
    response = client.post(reverse("admin:content_page_change", args=[page.pk]), data)
    assert response.status_code == 403
    page.refresh_from_db()
    assert page.revision == 4
    assert serialize_blocks(draft) == blocks
    published.refresh_from_db()
    assert published.title == "Прежняя публикация"


@pytest.mark.parametrize("action", ["_save", "_publish"])
@pytest.mark.parametrize("payload", ["json", "missing", "whitespace"])
@pytest.mark.parametrize("denied", ["page", "file", "festival", "site"])
def test_unauthorized_posts_do_not_parse_tables(
    client, saved_page, monkeypatch, action, payload, denied
):
    user, group, page, draft, _ = saved_page
    asset = ContentFile.objects.create(
        name="Книга", original_name="test.xlsx", file="test.xlsx"
    )
    draft.blocks.update(position=1)
    PageBlock.objects.create(version=draft, position=0, kind="table", file=asset)
    site = OrganizerTeam.objects.get(is_site=True)
    if denied in ("page", "file"):
        codename = "change_page" if denied == "page" else "view_contentfile"
        site.group.permissions.remove(
            Permission.objects.get(content_type__app_label="content", codename=codename)
        )
    elif denied == "festival":
        user.groups.remove(group)
    else:
        user.groups.remove(site.group)
        user.user_permissions.add(*site.group.permissions.all())
    parse = Mock(side_effect=AssertionError("Forbidden request parsed a workbook"))
    prepare = Mock(side_effect=AssertionError("Forbidden request prepared sheets"))
    monkeypatch.setattr("content.blocks.read_table_cached", parse)
    monkeypatch.setattr("content.admin.prepare_table_sheets", prepare)
    data = {
        "slug": page.slug,
        "title": "Запрещено",
        "version_revision": page.revision,
        action: "1",
    }
    if payload == "json":
        data["blocks"] = json.dumps(serialize_blocks(draft))
    elif payload == "whitespace":
        data["blocks"] = "   "
    response = client.post(reverse("admin:content_page_change", args=[page.pk]), data)
    assert response.status_code == 403
    parse.assert_not_called()
    prepare.assert_not_called()
    page.refresh_from_db()
    assert page.revision == 4


def test_no_add_permission_rejects_before_block_validation(
    client, saved_page, monkeypatch
):
    _, _, _, _, _ = saved_page
    site = OrganizerTeam.objects.get(is_site=True)
    site.group.permissions.remove(
        Permission.objects.get(content_type__app_label="content", codename="add_page")
    )
    validate = Mock(side_effect=AssertionError("Forbidden request validated blocks"))
    monkeypatch.setattr("content.admin.validate_blocks", validate)
    response = client.post(
        reverse("admin:content_page_add"),
        {
            "slug": "forbidden",
            "title": "Запрещено",
            "blocks": "[]",
            "_publish": "1",
        },
    )
    assert response.status_code == 403
    validate.assert_not_called()


@pytest.mark.parametrize("action", ["_save", "_publish"])
def test_authorized_table_is_parsed_before_write_transaction(
    client, saved_page, settings, tmp_path, monkeypatch, action
):
    import content.tables

    _, _, page, draft, _ = saved_page
    settings.CONTENT_MEDIA_ROOT = tmp_path
    book = Workbook()
    book.active["A1"] = "Первый лист"
    book.create_sheet("Второй")["A1"] = "Второй лист"
    stream = BytesIO()
    book.save(stream)
    asset = ContentFile.objects.create(
        name="Книга",
        original_name="table.xlsx",
        file=SimpleUploadedFile("table.xlsx", stream.getvalue()),
    )
    PageBlock.objects.create(version=draft, position=1, kind="table", file=asset)
    depth = len(connection.atomic_blocks)
    original = content.tables.read_table
    calls = []

    def read(*args, **kwargs):
        calls.append(len(connection.atomic_blocks))
        return original(*args, **kwargs)

    monkeypatch.setattr(content.tables, "read_table", read)
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {
            "slug": page.slug,
            "title": "Таблица",
            "version_revision": page.revision,
            "blocks": json.dumps(serialize_blocks(draft)),
            action: "1",
        },
    )
    assert response.status_code == 302
    assert calls == [depth]
    if action == "_publish":
        assert asset.table_sheets.count() == 2
