import os
import time
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.urls import reverse

from content.admin import ContentFileAdmin, ContentFileForm
from content.models import ContentFile, Page, PageBlock, PageVersion, SiteSettings
from content.uploads import MAX_CONTENT_FILE_SIZE


def upload(name, data):
    return SimpleUploadedFile(name, data)


@pytest.mark.django_db
@pytest.mark.parametrize("inline", [True, False])
def test_failed_upload_rolls_back_database_and_file(
    client, admin_user, settings, tmp_path, monkeypatch, inline
):
    settings.MEDIA_ROOT = tmp_path
    client.force_login(admin_user)

    def fail_log(*args, **kwargs):
        raise RuntimeError("simulated failure after save")

    monkeypatch.setattr(ContentFileAdmin, "log_addition", fail_log)
    url = reverse(
        "admin:content_contentfile_upload_inline"
        if inline
        else "admin:content_contentfile_add"
    )
    with pytest.raises(RuntimeError, match="simulated failure"):
        client.post(url, {"file": upload("example.pdf", b"test"), "_save": "1"})
    assert not ContentFile.objects.filter(original_name="example.pdf").exists()
    assert not list(tmp_path.glob("*.pdf"))


@pytest.mark.django_db
def test_storage_audit_preserves_library_files_and_reports_old_orphans(
    settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="library",
        original_name="library.pdf",
        file=upload("library.pdf", b"library"),
    )
    orphan = tmp_path / "orphan.pdf"
    orphan.write_bytes(b"orphan")
    old = time.time() - 7200
    os.utime(orphan, (old, old))
    (tmp_path / "recent.pdf").write_bytes(b"recent")
    output = StringIO()
    call_command("audit_content_storage", stdout=output)
    assert "orphan.pdf" in output.getvalue()
    assert asset.file.name not in output.getvalue()
    assert "recent.pdf" not in output.getvalue()
    assert orphan.exists() and asset.file.storage.exists(asset.file.name)


@pytest.mark.django_db
@pytest.mark.parametrize("missing_root", [False, True])
def test_storage_audit_detects_missing_files_without_modifying_records(
    settings, tmp_path, missing_root
):
    root = tmp_path / "library"
    settings.MEDIA_ROOT = root
    if not missing_root:
        root.mkdir()
    asset = ContentFile.objects.create(
        name="missing", original_name="missing.pdf", file="missing.pdf"
    )
    output = StringIO()
    with pytest.raises(CommandError, match="без физического файла"):
        call_command("audit_content_storage", stdout=output)
    assert "Отсутствует файл: missing.pdf" in output.getvalue()
    assert "Отсутствующих файлов: 1" in output.getvalue()
    assert ContentFile.objects.filter(pk=asset.pk, file="missing.pdf").exists()
    assert root.exists() == (not missing_root)


@pytest.mark.django_db
def test_failed_physical_deletion_is_logged_and_file_remains_detectable(
    client,
    admin_user,
    settings,
    tmp_path,
    monkeypatch,
    caplog,
    django_capture_on_commit_callbacks,
):
    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="file", original_name="file.pdf", file=upload("file.pdf", b"file")
    )
    path = Path(asset.file.path)
    old = time.time() - 7200
    os.utime(path, (old, old))

    def fail_delete(*args, **kwargs):
        raise OSError("sensitive path")

    monkeypatch.setattr(asset.file.storage, "delete", fail_delete)
    client.force_login(admin_user)
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("admin:content_contentfile_delete", args=[asset.pk]),
            {"post": "yes"},
        )
    assert response.status_code == 302
    assert not ContentFile.objects.filter(pk=asset.pk).exists()
    assert path.exists()
    assert (
        "Не удалось удалить файл" in caplog.text and "sensitive path" not in caplog.text
    )
    output = StringIO()
    call_command("audit_content_storage", stdout=output)
    assert path.name in output.getvalue()


@pytest.mark.django_db
def test_inline_upload_checks_permissions_formats_and_csrf(
    client, admin_user, django_user_model, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    url = reverse("admin:content_contentfile_upload_inline")
    staff = django_user_model.objects.create_user(
        "no-upload@example.invalid", is_staff=True
    )
    client.force_login(staff)
    assert client.post(url, {"file": upload("a.txt", b"test")}).status_code == 403
    client.force_login(admin_user)
    secure = Client(enforce_csrf_checks=True)
    secure.force_login(admin_user)
    assert secure.post(url, {"file": upload("a.txt", b"test")}).status_code == 403
    assert (
        client.post(
            url, {"kind": "image", "file": upload("a.txt", b"test")}
        ).status_code
        == 400
    )
    assert client.post(url, {"file": upload("a.exe", b"test")}).status_code == 400
    result = client.post(url, {"kind": "file", "file": upload("a.txt", b"test")})
    assert result.status_code == 200
    obj = ContentFile.objects.get(pk=result.json()["id"])
    assert obj.name == obj.original_name == "a.txt"
    assert obj.file.read() == b"test"


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("document.exe", b"file"),
        ("document.exe.pdf", b"file"),
        ("document.pdf", b"MZ executable"),
        ("image.png", b"not a png"),
        ("table.xlsx", b"not an xlsx"),
        ("payload.xyz", b"unknown"),
        ("drawing.svg", b"<svg></svg>"),
        ("drawing.svg", b'<svg xmlns="http://www.w3.org/2000/svg">'),
        ("drawing.svg", b'<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg"/>'),
        ("image.gif", b"not a gif"),
    ],
)
def test_rejects_executables_and_invalid_preview_formats(name, data):
    form = ContentFileForm({"name": "Пример"}, {"file": upload(name, data)})
    assert not form.is_valid()
    assert "file" in form.errors


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("image.gif", b"GIF89a"),
        ("drawing.svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
        ("video.mp4", b"video"),
        ("audio.mp3", b"audio"),
        ("document.pdf", b"document"),
        ("archive.zip", b"archive"),
    ],
)
def test_accepts_allowed_types_and_uses_original_filename(name, data):
    form = ContentFileForm({"name": ""}, {"file": upload(name, data)})
    assert form.is_valid(), form.errors
    assert form.cleaned_data["file"].name == name


def test_does_not_accept_a_separate_display_name():
    form = ContentFileForm(
        {"name": "Правила"}, {"file": upload("rules.pdf", b"document")}
    )
    assert form.is_valid(), form.errors
    assert "name" not in form.cleaned_data


def test_rejects_oversized_file():
    file = upload("document.pdf", b"data")
    file.size = MAX_CONTENT_FILE_SIZE + 1
    form = ContentFileForm({"name": "Пример"}, {"file": file})
    assert not form.is_valid()
    assert "20 МБ" in form.errors["file"][0]


def test_accepts_workbook():
    buffer = BytesIO()
    with ZipFile(buffer, "w") as book:
        book.writestr("[Content_Types].xml", "")
        book.writestr("xl/workbook.xml", "")
    form = ContentFileForm(
        {"name": "Расписание"}, {"file": upload("schedule.xlsx", buffer.getvalue())}
    )
    assert form.is_valid(), form.errors


@pytest.mark.django_db
def test_organizers_receive_file_permissions():
    group = Group.objects.get(name="Организаторы РИ-фест")
    assert set(
        group.permissions.filter(
            content_type__app_label="content", content_type__model="contentfile"
        ).values_list("codename", flat=True)
    ) == {
        "add_contentfile",
        "change_contentfile",
        "delete_contentfile",
        "view_contentfile",
    }


@pytest.mark.django_db
def test_download_requires_permission_and_preserves_original_filename(
    client, admin_user, django_user_model, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="Документ",
        original_name="Правила.pdf",
        file=upload("rules.pdf", b"sample document"),
    )
    url = reverse("admin:content_contentfile_download", args=[asset.pk])
    assert client.get(url).status_code == 302
    staff = django_user_model.objects.create_user(
        email="no-download@example.invalid", password="example-password", is_staff=True
    )
    client.force_login(staff)
    assert client.get(url).status_code == 403
    client.force_login(admin_user)
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/octet-stream"
    assert response["Content-Disposition"] == (
        "attachment; filename*=utf-8''%D0%9F%D1%80%D0%B0%D0%B2%D0%B8%D0%BB%D0%B0.pdf"
    )
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in response["Cache-Control"]
    assert b"".join(response.streaming_content) == b"sample document"
    assert client.post(url).status_code == 405
    asset.file.delete(save=False)
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_image_preview_requires_file_permission_and_never_serves_other_types(
    client, admin_user, django_user_model, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    png = b"\x89PNG\r\n\x1a\nexample"
    image = ContentFile.objects.create(
        name="Изображение", original_name="image.png", file=upload("image.png", png)
    )
    document = ContentFile.objects.create(
        name="Документ",
        original_name="document.pdf",
        file=upload("document.pdf", b"pdf"),
    )
    url = reverse("admin:content_contentfile_preview", args=[image.pk])
    assert client.get(url).status_code == 302
    staff = django_user_model.objects.create_user(
        email="no-file-access@example.invalid",
        password="example-password",
        is_staff=True,
    )
    client.force_login(staff)
    assert client.get(url).status_code == 403
    client.force_login(admin_user)
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in response["Cache-Control"]
    assert b"".join(response.streaming_content) == png
    assert client.post(url).status_code == 405
    document_url = reverse("admin:content_contentfile_preview", args=[document.pk])
    missing_url = reverse("admin:content_contentfile_preview", args=[999999])
    assert client.get(document_url).status_code == 404
    assert client.get(missing_url).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_file_delete_dialog_uses_django_permissions_and_protection(
    client, admin_user, django_user_model, settings, tmp_path, monkeypatch
):
    from django.contrib import admin

    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="Тест", original_name="test.txt", file=upload("test.txt", b"example")
    )
    url = reverse("admin:content_contentfile_delete_dialog", args=[asset.pk])
    staff = django_user_model.objects.create_user(
        "file-denied@example.invalid", is_staff=True
    )
    client.force_login(staff)
    assert client.get(url).status_code == 403
    client.force_login(admin_user)
    assert "Удалить файл «test.txt»?" in client.get(url).content.decode()
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(admin_user)
    assert csrf_client.post(url, {"_form_submitted": "on"}).status_code == 403
    model_admin = admin.site._registry[ContentFile]
    original = model_admin.get_deleted_objects
    monkeypatch.setattr(
        model_admin,
        "get_deleted_objects",
        lambda objects, request: (
            ["Файл: Тест", ["Связанная страница"]],
            {"Файлы": 1, "Страницы": 1},
            set(),
            [],
        ),
    )
    assert "Связанная страница" in client.get(url).content.decode()
    monkeypatch.setattr(
        model_admin,
        "get_deleted_objects",
        lambda objects, request: ([], {}, set(), ["Защищённая связь"]),
    )
    blocked = client.get(url)
    assert "data-confirmation-blocked" in blocked.content.decode()
    assert "Защищённая связь" in blocked.content.decode()
    client.post(url, {"_form_submitted": "on"})
    assert ContentFile.objects.filter(pk=asset.pk).exists()
    ordinary_url = reverse("admin:content_contentfile_delete", args=[asset.pk])
    for missing, protected in ((set(), ["Защищённая связь"]), ({"страница"}, [])):
        monkeypatch.setattr(
            model_admin,
            "get_deleted_objects",
            lambda objects, request: ([], {}, missing, protected),
        )
        html = client.get(ordinary_url).content.decode()
        assert "Назад к файлам" in html
        assert reverse("admin:content_contentfile_changelist") in html
        assert "Да, удалить" not in html
        client.post(ordinary_url, {"post": "yes"})
        assert ContentFile.objects.filter(pk=asset.pk).exists()
    monkeypatch.setattr(model_admin, "get_deleted_objects", original)
    response = client.post(url, {"_form_submitted": "on"})
    assert response["HX-Redirect"]
    assert not ContentFile.objects.filter(pk=asset.pk).exists()


@pytest.mark.django_db
def test_file_delete_dialog_lists_page_and_site_settings_use(
    client, admin_user, settings, tmp_path
):
    settings.CONTENT_MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="logo.png", original_name="logo.png", file=upload("logo.png", b"image")
    )
    settings = SiteSettings.objects.get(pk=1)
    settings.logo = asset
    settings.save()
    page = Page.objects.create(slug="image-use")
    version = PageVersion.objects.create(page=page, state="draft", title="Страница")
    PageBlock.objects.create(version=version, position=0, kind="image", file=asset)
    client.force_login(admin_user)
    url = reverse("admin:content_contentfile_delete_dialog", args=[asset.pk])
    html = client.get(url).content.decode()
    assert "Страница — Черновик" in html
    assert "Настройки сайта — логотип или иконка" in html
    assert "Уберите файл из настроек сайта" in html
    assert "data-confirmation-hide-submit" in html
    client.post(url, {"_form_submitted": "on"})
    assert ContentFile.objects.filter(pk=asset.pk).exists()


@pytest.mark.django_db
def test_file_actions_and_protected_versions(
    client, admin_user, django_user_model, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    asset = ContentFile.objects.create(
        name="file.txt", original_name="file.txt", file=upload("file.txt", b"data")
    )
    page = Page.objects.create(slug="test-page", published_slug="test-page")
    for state in (PageVersion.State.DRAFT, PageVersion.State.PUBLISHED):
        version = PageVersion.objects.create(page=page, state=state, title="Пример")
        PageBlock.objects.create(version=version, position=0, kind="file", file=asset)

    client.force_login(admin_user)
    listing = client.get(
        reverse("admin:content_contentfile_changelist")
    ).content.decode()
    assert (
        reverse("admin:content_contentfile_delete_dialog", args=[asset.pk]) in listing
    )
    assert f"Удалить {asset.original_name}" in listing
    dialog = client.get(
        reverse("admin:content_contentfile_delete_dialog", args=[asset.pk])
    )
    html = dialog.content.decode()
    assert html.count("Пример") == 1
    assert "Черновик, Опубликована" in html
    assert "data-confirmation-hide-submit" in html
    assert "Page block:" not in html
    client.post(
        reverse("admin:content_contentfile_delete_dialog", args=[asset.pk]),
        {"_form_submitted": "on"},
    )
    assert ContentFile.objects.filter(pk=asset.pk).exists()

    viewer = django_user_model.objects.create_user(
        "view-file@example.invalid", is_staff=True
    )
    group = Group.objects.get(name="Организаторы РИ-фест")
    group.permissions.remove(Permission.objects.get(codename="delete_contentfile"))
    viewer.groups.add(group)
    viewer.user_permissions.add(Permission.objects.get(codename="view_contentfile"))
    client.force_login(viewer)
    listing = client.get(
        reverse("admin:content_contentfile_changelist")
    ).content.decode()
    assert f"Скачать {asset.original_name}" in listing
    assert f"Удалить {asset.original_name}" not in listing


@pytest.mark.django_db(transaction=True)
def test_admin_upload_is_private_immutable_and_deleted(
    client, admin_user, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    client.force_login(admin_user)
    response = client.post(
        reverse("admin:content_contentfile_add"),
        {"name": "Правила", "file": upload("rules.pdf", b"example")},
    )
    assert response.status_code == 302
    asset = ContentFile.objects.get(original_name="rules.pdf")
    assert asset.name == "rules.pdf"
    assert asset.original_name == "rules.pdf"
    assert asset.file.read() == b"example"
    with pytest.raises(ValueError):
        _ = asset.file.url
    path = asset.file.path
    change = reverse("admin:content_contentfile_change", args=[asset.pk])
    response = client.post(
        change,
        {"name": "Правила новые", "file": upload("replacement.pdf", b"replaced")},
    )
    assert response.status_code == 302
    asset.refresh_from_db()
    assert asset.name == asset.original_name == "rules.pdf"
    assert asset.file.read() == b"example"
    response = client.post(
        reverse("admin:content_contentfile_delete", args=[asset.pk]), {"post": "yes"}
    )
    assert response.status_code == 302
    assert not ContentFile.objects.filter(pk=asset.pk).exists()
    assert not Path(path).exists()
