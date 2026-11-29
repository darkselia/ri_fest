from io import BytesIO
from zipfile import ZipFile

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Color, Font, PatternFill

from content.blocks import validate_blocks
from content.models import ContentFile, Page, PageBlock, PageVersion
from content.tables import read_table


@pytest.fixture
def table_file(settings, tmp_path):
    settings.CONTENT_MEDIA_ROOT = tmp_path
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
def test_table_preview_and_published_version_access(client, admin_user, table_file):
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
