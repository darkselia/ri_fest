import json
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Color, Font, PatternFill

from content.blocks import validate_blocks
from content.models import ContentFile, ContentTableSheet, Page, PageBlock, PageVersion
from content.tables import read_table


@pytest.fixture
def table_file(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    book = Workbook()
    sheet = book.active
    sheet.title = "Первый"
    sheet.merge_cells("A1:B1")
    sheet["A1"] = "<script>alert(1)</script>"
    sheet["A1"].font = Font(bold=True)
    sheet["A1"].fill = PatternFill("solid", fgColor="FFFF0000")
    sheet["A2"] = "=1+1"
    book.create_sheet("Второй")["A1"] = "Текст"
    book.create_sheet("Секрет").sheet_state = "hidden"
    book["Секрет"]["A1"] = "Скрытые данные"
    data = BytesIO()
    book.save(data)
    return ContentFile.objects.create(
        name="sample.xlsx",
        original_name="sample.xlsx",
        file=SimpleUploadedFile("sample.xlsx", data.getvalue()),
    )


@pytest.mark.django_db
def test_table_xlsx_shows_visible_sheets_and_safe_cells(client, table_file):
    page = Page.objects.create(slug="table", published_slug="table")
    version = PageVersion.objects.create(page=page, state="published", title="Таблица")
    PageBlock.objects.create(version=version, kind="table", position=0, file=table_file)
    html = client.get(reverse("content_page", args=["table"])).content.decode()
    assert "Первый" in html and "Второй" in html
    assert "Секрет" not in html and "Скрытые данные" not in html
    assert "&lt;script&gt;" in html and "<script>alert(1)</script>" not in html
    assert 'colspan="2"' in html and "font-weight:bold" in html
    assert "background-color:#FF0000" in html
    assert read_table(table_file)["missing_formula"]


@pytest.mark.django_db
def test_rejects_huge_hidden_merge_before_loading_workbook(
    settings, tmp_path, monkeypatch
):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    book = Workbook()
    book.active["A1"] = "Видимый лист"
    book.create_sheet("Скрытый").sheet_state = "hidden"
    original = BytesIO()
    book.save(original)
    modified = BytesIO()
    with ZipFile(original) as source, ZipFile(modified, "w") as target:
        for entry in source.infolist():
            data = source.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet2.xml":
                data = data.replace(
                    b"</worksheet>",
                    b'<mergeCells count="1"><mergeCell ref="A1:XFD1048576"/></mergeCells></worksheet>',
                )
            target.writestr(entry, data)
    asset = ContentFile.objects.create(
        name="huge.xlsx",
        original_name="huge.xlsx",
        file=SimpleUploadedFile("huge.xlsx", modified.getvalue()),
    )

    def must_not_load(*args, **kwargs):
        raise AssertionError("Книга начала загружаться до проверки сложности")

    monkeypatch.setattr("content.tables.load_workbook", must_not_load)
    with pytest.raises(ValidationError, match="слишком сложная"):
        read_table(asset)


@pytest.mark.django_db
def test_rejects_excessive_archive_entries_before_loading(
    settings, tmp_path, monkeypatch
):
    from content.tables import MAX_ARCHIVE_ENTRIES

    settings.CONTENT_MEDIA_ROOT = tmp_path
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for index in range(MAX_ARCHIVE_ENTRIES + 1):
            archive.writestr(f"empty/{index}", b"")
    asset = ContentFile.objects.create(
        name="many.xlsx",
        original_name="many.xlsx",
        file=SimpleUploadedFile("many.xlsx", data.getvalue()),
    )
    monkeypatch.setattr(
        "content.tables.load_workbook",
        lambda *args, **kwargs: pytest.fail("Книга загружена до проверки"),
    )
    with pytest.raises(ValidationError, match="слишком много вложенных файлов"):
        read_table(asset)


@pytest.mark.django_db
def test_real_settlement_workbook_passes_complexity_check(settings, tmp_path):
    data = (settings.BASE_DIR / "assets/ri-fest-2027-lodging.xlsx").read_bytes()
    settings.CONTENT_MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="settlement.xlsx",
        original_name="settlement.xlsx",
        file=SimpleUploadedFile("settlement.xlsx", data),
    )
    result = read_table(asset)
    assert len(result["sheets"]) == 6
    assert any(sheet["rows"] for sheet in result["sheets"])


@pytest.mark.django_db
def test_table_csv_and_invalid_file(settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="sample.csv",
        original_name="sample.csv",
        file=SimpleUploadedFile("sample.csv", "А;Б\n1;2".encode()),
    )
    assert read_table(asset)["sheets"][0]["rows"][0]["cells"][1]["value"] == "Б"
    assert (
        validate_blocks([{"kind": "table", "file_id": asset.pk}])[0]["file_id"]
        == asset.pk
    )
    bad = ContentFile.objects.create(
        name="bad.csv",
        original_name="bad.csv",
        file=SimpleUploadedFile("bad.csv", b"\xff\xfe"),
    )
    with pytest.raises(ValidationError, match="Блок 1"):
        validate_blocks([{"kind": "table", "file_id": bad.pk}])


@pytest.mark.django_db
def test_table_trims_only_trailing_empty_rows(settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    book = Workbook()
    sheet = book.active
    sheet["A1"] = 0
    sheet["A3"] = "=1+1"
    sheet["B3"] = "Объединение"
    sheet.merge_cells("B3:B5")
    sheet["A8"].fill = PatternFill("solid", fgColor="FFFF0000")
    data = BytesIO()
    book.save(data)
    asset = ContentFile.objects.create(
        name="rows.xlsx",
        original_name="rows.xlsx",
        file=SimpleUploadedFile("rows.xlsx", data.getvalue()),
    )
    result = read_table(asset)
    assert len(result["sheets"][0]["rows"]) == 5
    assert result["sheets"][0]["rows"][0]["cells"][0]["value"] == 0
    assert result["missing_formula"]

    csv_asset = ContentFile.objects.create(
        name="rows.csv",
        original_name="rows.csv",
        file=SimpleUploadedFile("rows.csv", b"A;B\n;\n0;2\n;\n ; "),
    )
    assert len(read_table(csv_asset)["sheets"][0]["rows"]) == 3


@pytest.mark.django_db
def test_table_ignores_styled_empty_rows_before_checking_limits(settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    book = Workbook()
    for index in range(6):
        sheet = book.active if index == 0 else book.create_sheet()
        sheet["A1"] = "Данные"
        sheet.merge_cells("A1:F1")
        sheet.column_dimensions.group("A", "F")
        sheet.column_dimensions["A"].width = 30.5
        sheet["Z1009"].fill = PatternFill("solid", fgColor="FFFF0000")
    data = BytesIO()
    book.save(data)
    asset = ContentFile.objects.create(
        name="settlement.xlsx",
        original_name="settlement.xlsx",
        file=SimpleUploadedFile("settlement.xlsx", data.getvalue()),
    )
    sheets = read_table(asset)["sheets"]
    assert [len(sheet["rows"]) for sheet in sheets] == [1] * 6
    assert sheets[0]["widths"][:6] == [213] * 6

    book.active["A5001"] = "Данные за пределом ограничения"
    data = BytesIO()
    book.save(data)
    large_asset = ContentFile.objects.create(
        name="large.xlsx",
        original_name="large.xlsx",
        file=SimpleUploadedFile("large.xlsx", data.getvalue()),
    )
    with pytest.raises(ValidationError, match="слишком большая"):
        read_table(large_asset)


@pytest.mark.django_db
def test_table_trims_empty_columns_preserving_formulas_and_merges(settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "Начало"
    sheet["C1"] = "=1+1"
    sheet["E1"] = 0
    sheet.merge_cells("E1:G1")
    sheet["Z1"].fill = PatternFill("solid", fgColor="FFFF0000")
    data = BytesIO()
    book.save(data)
    asset = ContentFile.objects.create(
        name="columns.xlsx",
        original_name="columns.xlsx",
        file=SimpleUploadedFile("columns.xlsx", data.getvalue()),
    )
    result = read_table(asset)
    assert len(result["sheets"][0]["widths"]) == 7
    assert result["sheets"][0]["rows"][0]["cells"][-1]["colspan"] == 3
    assert result["missing_formula"]

    csv_asset = ContentFile.objects.create(
        name="columns.csv",
        original_name="columns.csv",
        file=SimpleUploadedFile("columns.csv", b"A,,,\n,,0,\n"),
    )
    rows = read_table(csv_asset)["sheets"][0]["rows"]
    assert len(rows[1]["cells"]) == 3
    assert rows[1]["cells"][2]["value"] == "0"


@pytest.mark.django_db
def test_table_uses_workbook_zoom_font_and_theme_colors(client, settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    book = Workbook()
    sheet = book.active
    sheet.sheet_view.zoomScale = 50
    sheet["A1"] = "Расписание"
    sheet["A1"].font = Font(name="Times New Roman", size=20)
    sheet["A1"].fill = PatternFill("solid", fgColor=Color(theme=9))
    sheet["B1"].fill = PatternFill("solid", fgColor=Color(indexed=5))
    sheet["C1"] = CellRichText(TextBlock(InlineFont(b=True), "Занятие"), " <текст>")
    data = BytesIO()
    book.save(data)
    asset = ContentFile.objects.create(
        name="schedule.xlsx",
        original_name="schedule.xlsx",
        file=SimpleUploadedFile("schedule.xlsx", data.getvalue()),
    )
    result = read_table(asset)["sheets"][0]
    assert result["zoom"] == 50
    assert "font-family:'Times New Roman'" in result["rows"][0]["cells"][0]["style"]
    assert "background-color:#F79646" in result["rows"][0]["cells"][0]["style"]
    assert "background-color:#FFFF00" in result["rows"][0]["cells"][1]["style"]
    segments = result["rows"][0]["cells"][2]["segments"]
    assert segments[0]["value"] == "Занятие"
    assert "font-weight:bold" in segments[0]["style"]
    assert segments[1]["value"] == " <текст>"
    page = Page.objects.create(slug="schedule", published_slug="schedule")
    version = PageVersion.objects.create(page=page, state="published", title="Таблица")
    PageBlock.objects.create(version=version, kind="table", position=0, file=asset)
    html = client.get(reverse("content_page", args=["schedule"])).content.decode()
    assert "&lt;текст&gt;" in html and "<текст>" not in html


@pytest.mark.django_db
def test_table_rejects_macro_and_ambiguous_csv(settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("xl/vbaProject.bin", b"macro")
    asset = ContentFile.objects.create(
        name="macro.xlsx",
        original_name="macro.xlsx",
        file=SimpleUploadedFile("macro.xlsx", data.getvalue()),
    )
    with pytest.raises(ValidationError, match="макросами"):
        read_table(asset)
    ambiguous = ContentFile.objects.create(
        name="ambiguous.csv",
        original_name="ambiguous.csv",
        file=SimpleUploadedFile("ambiguous.csv", b"a,b\nc;d"),
    )
    with pytest.raises(ValidationError, match="разделитель"):
        read_table(ambiguous)


@pytest.mark.django_db
def test_table_preview_and_published_version_access(
    client, admin_user, django_user_model, table_file
):
    page = Page.objects.create(slug="private-table", published_slug="private-table")
    published = PageVersion.objects.create(
        page=page, state="published", title="Таблица", login_required=True
    )
    draft = PageVersion.objects.create(page=page, state="draft", title="Черновик")
    PageBlock.objects.create(
        version=published, kind="table", position=0, file=table_file
    )
    PageBlock.objects.create(version=draft, kind="text", position=0, text="Новый текст")
    url = reverse("content_page", args=[page.slug])
    assert client.get(url).status_code == 302
    client.force_login(admin_user)
    content = client.get(url).content.decode()
    assert "Первый" in content and "Новый текст" not in content
    preview = client.post(
        reverse("admin:content_page_preview"),
        {"blocks": '[{"kind":"table","file_id":%d}]' % table_file.pk},
    )
    assert preview.status_code == 200
    assert "формулы без сохранённого результата" in preview.content.decode()
    assert "Текст</td>" not in preview.content.decode()
    preview_sheet = reverse(
        "admin:content_contentfile_table_sheet", args=[table_file.pk, 1]
    )
    assert "Текст" in client.get(preview_sheet).content.decode()
    client.logout()
    assert client.get(preview_sheet).status_code == 302
    staff = django_user_model.objects.create_user(
        email="no-table-access@example.invalid",
        password="example-password",
        is_staff=True,
    )
    client.force_login(staff)
    assert client.get(preview_sheet).status_code == 403


@pytest.mark.django_db
def test_same_table_is_parsed_once_per_request(client, admin_user, table_file):
    blocks = [{"kind": "table", "file_id": table_file.pk}] * 2
    page = Page.objects.create(slug="repeated-table", published_slug="repeated-table")
    published = PageVersion.objects.create(
        page=page, state="published", title="Таблица"
    )
    for position in range(2):
        PageBlock.objects.create(
            version=published, kind="table", position=position, file=table_file
        )
    client.force_login(admin_user)
    requests = [
        ("get", reverse("content_page", args=[page.slug]), None),
        ("post", reverse("admin:content_page_preview"), {"blocks": json.dumps(blocks)}),
        (
            "post",
            reverse("admin:content_page_add"),
            {
                "slug": "repeated-draft",
                "title": "Черновик",
                "blocks": json.dumps(blocks),
                "_save": "1",
            },
        ),
    ]
    for (method, url, data), expected in zip(requests, (1, 1, 0), strict=True):
        with patch("content.tables.read_table", wraps=read_table) as parse:
            response = (
                getattr(client, method)(url, data=data) if data else client.get(url)
            )
        assert response.status_code in (200, 302)
        assert parse.call_count == expected
    assert Page.objects.filter(slug="repeated-draft").exists()


@pytest.mark.django_db
def test_publication_prepares_sheets_and_protects_lazy_loading(
    client, admin_user, table_file
):
    client.force_login(admin_user)
    data = {
        "slug": "lazy-table",
        "title": "Таблица",
        "_publish": "1",
        "blocks": json.dumps([{"kind": "table", "file_id": table_file.pk}]),
    }
    with patch("content.tables.read_table", wraps=read_table) as parse:
        response = client.post(reverse("admin:content_page_add"), data)
    assert response.status_code == 302
    assert parse.call_count == 1
    assert ContentTableSheet.objects.filter(file=table_file).count() == 2
    page = Page.objects.get(slug="lazy-table")
    block = page.versions.get(state="published").blocks.get()
    sheet_url = reverse("content_file_table_sheet", args=[table_file.pk, 1])
    client.logout()
    with patch(
        "content.tables.read_table", side_effect=AssertionError("unexpected parse")
    ):
        response = client.get(reverse("content_page", args=[page.slug]))
        assert response.status_code == 200
        html = response.content.decode()
        assert sheet_url in html
        assert "Первый" in html and "Второй" in html
        assert "&lt;script&gt;" in html and "<script>alert(1)</script>" not in html
        assert "Текст</td>" not in html
        response = client.get(sheet_url)
        assert response.status_code == 200 and "Текст" in response.content.decode()
        assert response["Cache-Control"] == "private, no-store"

    published = block.version
    published.login_required = True
    published.save(update_fields=["login_required"])
    assert client.get(sheet_url).status_code == 302
    client.force_login(admin_user)
    assert client.get(sheet_url).status_code == 200
    block.visible = False
    block.save(update_fields=["visible"])
    assert client.get(sheet_url).status_code == 404
    block.visible = True
    block.save(update_fields=["visible"])
    published.state = "draft"
    page.versions.filter(state="draft").delete()
    published.save(update_fields=["state"])
    assert client.get(sheet_url).status_code == 404


@pytest.mark.django_db
def test_table_sheet_link_survives_republication_and_requires_visible_access(
    client, admin_user, table_file
):
    client.force_login(admin_user)
    blocks = json.dumps([{"kind": "table", "file_id": table_file.pk}])
    response = client.post(
        reverse("admin:content_page_add"),
        {"slug": "stable-table", "title": "Таблица", "blocks": blocks, "_publish": "1"},
    )
    assert response.status_code == 302
    page = Page.objects.get(slug="stable-table")
    old_block = page.versions.get(state="published").blocks.get()
    url = reverse("content_file_table_sheet", args=[table_file.pk, 1])
    client.logout()
    assert url in client.get(reverse("content_page", args=[page.slug])).content.decode()
    assert client.get(url).status_code == 200

    client.force_login(admin_user)
    response = client.post(
        reverse("admin:content_page_change", args=[page.pk]),
        {
            "slug": page.slug,
            "title": "Таблица",
            "blocks": blocks,
            "version_revision": page.revision,
            "_publish": "1",
        },
    )
    assert response.status_code == 302
    page.refresh_from_db()
    published = page.versions.get(state="published")
    block = published.blocks.get()
    assert block.pk != old_block.pk
    client.logout()
    assert url in client.get(reverse("content_page", args=[page.slug])).content.decode()
    assert "Текст" in client.get(url).content.decode()

    published.login_required = True
    published.save(update_fields=["login_required"])
    assert client.get(url).status_code == 302
    client.force_login(admin_user)
    assert client.get(url).status_code == 200
    assert client.post(url).status_code == 405
    assert (
        client.get(
            reverse("content_file_table_sheet", args=[table_file.pk, 99])
        ).status_code
        == 404
    )
    block.visible = False
    block.save(update_fields=["visible"])
    assert client.get(url).status_code == 404
    block.visible = True
    block.save(update_fields=["visible"])
    page.published_slug = None
    page.save(update_fields=["published_slug"])
    assert client.get(url).status_code == 404
    other = Page.objects.create(slug="other-table", published_slug="other-table")
    version = PageVersion.objects.create(page=other, state="published", title="Другая")
    other_block = PageBlock.objects.create(
        version=version, kind="table", file=table_file, position=0
    )
    client.logout()
    assert client.get(url).status_code == 200
    other_block.visible = False
    other_block.save(update_fields=["visible"])
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_cached_table_is_reused_when_another_page_is_published(
    client, admin_user, table_file
):
    client.force_login(admin_user)
    blocks = json.dumps([{"kind": "table", "file_id": table_file.pk}])
    first = client.post(
        reverse("admin:content_page_add"),
        {"slug": "first-table", "title": "Первая", "blocks": blocks, "_publish": "1"},
    )
    assert first.status_code == 302
    with patch(
        "content.tables.read_table", side_effect=AssertionError("unexpected parse")
    ):
        second = client.post(
            reverse("admin:content_page_add"),
            {
                "slug": "second-table",
                "title": "Вторая",
                "blocks": blocks,
                "_publish": "1",
            },
        )
        assert second.status_code == 302
    assert ContentTableSheet.objects.filter(file=table_file).count() == 2


@pytest.mark.django_db
def test_prepare_cache_for_existing_publication_is_repeatable(table_file):
    page = Page.objects.create(slug="old-table", published_slug="old-table")
    version = PageVersion.objects.create(page=page, state="published", title="Таблица")
    PageBlock.objects.create(version=version, kind="table", position=0, file=table_file)
    with patch("content.tables.read_table", wraps=read_table) as parse:
        call_command("prepare_table_cache")
        call_command("prepare_table_cache")
    assert parse.call_count == 1
    assert ContentTableSheet.objects.filter(file=table_file).count() == 2


@pytest.mark.django_db
def test_preview_of_unpublished_table_only_exposes_sheets_to_authorized_staff(
    client, admin_user, table_file
):
    client.force_login(admin_user)
    response = client.post(
        reverse("admin:content_page_preview"),
        {"blocks": json.dumps([{"kind": "table", "file_id": table_file.pk}])},
    )
    assert response.status_code == 200
    assert ContentTableSheet.objects.filter(file=table_file).count() == 2
    sheet_url = reverse(
        "admin:content_contentfile_table_sheet", args=[table_file.pk, 1]
    )
    assert "Текст" in client.get(sheet_url).content.decode()
    assert (
        client.get(reverse("content_table_sheet", args=[9999, 9999, 1])).status_code
        == 404
    )
    client.logout()
    assert client.get(sheet_url).status_code == 302
