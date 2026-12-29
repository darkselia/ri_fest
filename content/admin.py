import json
import logging
from pathlib import Path

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import URLValidator
from django.db import DatabaseError, transaction
from django.db.models import Case, CharField, Exists, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce, Concat
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseNotAllowed,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.text import capfirst
from django.views.decorators.csrf import csrf_protect
from unfold.admin import ModelAdmin, StackedInline
from unfold.contrib.forms.widgets import WysiwygWidget
from unfold.decorators import action
from unfold.forms import BaseDialogForm
from unfold.widgets import (
    UnfoldAdminSelect2Widget,
    UnfoldAdminTextInputWidget,
    UnfoldBooleanWidget,
)

from festivals.access import managed_festivals

from .blocks import replace_blocks, serialize_blocks, validate_blocks
from .formats import (
    ALLOWED_EXTENSIONS,
    IMAGE_EXTENSIONS,
    IMAGE_MIME_TYPES,
    TABLE_EXTENSIONS,
    image_content_security_policy,
)
from .models import (
    ContentFile,
    ContentTableSheet,
    Page,
    PageBlock,
    PageVersion,
    SiteLink,
    SiteSettings,
    settings_revision,
)
from .storage import delete_content_file
from .table_cache import (
    TABLE_RENDER_VERSION,
    ensure_table_sheets,
    prepare_table_sheets,
    save_table_sheets,
)
from .uploads import validate_content_file
from .views import prepare_blocks, table_sheet_response

logger = logging.getLogger(__name__)


class ContentFileForm(forms.ModelForm):
    class Meta:
        model = ContentFile
        fields = ("file",)
        help_texts = {
            "file": (
                "Не более 20 МБ. Изображения: PNG, JPEG, WebP, GIF, SVG; видео: MP4, "
                "WebM, MOV, M4V; аудио: MP3, WAV, OGG, M4A, FLAC; документы: PDF, "
                "TXT, CSV, DOCX, XLSX, PPTX, ODT, ODS, ODP; архивы: ZIP, 7Z, RAR, TAR, GZ."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["file"].widget.attrs["accept"] = ",".join(
                sorted(ALLOWED_EXTENSIONS)
            )

    def clean_file(self):
        upload = self.cleaned_data["file"]
        validate_content_file(upload)
        return upload


class DeleteFileDialogForm(BaseDialogForm):
    form_before_template = "admin/content/contentfile/delete_dialog_details.html"

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        model_admin = admin.site._registry[ContentFile]
        self.obj = get_object_or_404(ContentFile, pk=object_id)
        if not model_admin.has_delete_permission(request, self.obj):
            raise PermissionDenied
        self.deleted, self.counts, self.perms_lacking, self.protected = (
            model_admin.get_deleted_objects([self.obj], request)
        )

    def clean(self):
        data = super().clean()
        if self.perms_lacking or self.protected:
            raise ValidationError("Этот файл нельзя удалить.")
        return data

    def get_before_template_context(self, request, object_id):
        pages = {}
        for block in PageBlock.objects.filter(file=self.obj).select_related("version"):
            version = block.version
            page = pages.setdefault(
                version.page_id, {"title": version.title, "states": set()}
            )
            if version.state == PageVersion.State.DRAFT:
                page["title"] = version.title
            page["states"].add(version.state)
        for page in pages.values():
            page["states"] = [
                label
                for state, label in PageVersion.State.choices
                if state in page["states"]
            ]
        site_settings_used = SiteSettings.objects.filter(
            Q(logo=self.obj) | Q(favicon=self.obj)
        ).exists()
        known_models = ([PageBlock] if pages else []) + (
            [SiteSettings] if site_settings_used else []
        )
        known_prefixes = tuple(
            f"{capfirst(model._meta.verbose_name)}:" for model in known_models
        )
        return {
            "object": self.obj,
            "deleted_objects": self.deleted,
            "model_count": self.counts.items(),
            "has_related_objects": sum(self.counts.values()) > 1,
            "perms_lacking": self.perms_lacking
            - ({str(SiteSettings._meta.verbose_name)} if site_settings_used else set()),
            "protected": [
                item for item in self.protected if not item.startswith(known_prefixes)
            ],
            "protected_pages": list(pages.values()),
            "protected_site_settings": site_settings_used,
            "blocked": bool(self.perms_lacking or self.protected),
        }


DELETE_FILE_DIALOG = {
    "title": "Удалить файл",
    "form_submit_text": "Удалить файл",
    "form_class": DeleteFileDialogForm,
}


class DeletePageDialogForm(BaseDialogForm):
    form_before_template = "admin/content/page/delete_dialog_details.html"

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        self.obj = get_object_or_404(Page, pk=object_id)
        model_admin = admin.site._registry[Page]
        if not model_admin.has_delete_permission(request, self.obj):
            raise PermissionDenied
        _, _, self.perms_lacking, self.protected = model_admin.get_deleted_objects(
            [self.obj], request
        )

    def clean(self):
        data = super().clean()
        if self.perms_lacking or self.protected:
            raise ValidationError("Эту страницу нельзя удалить.")
        return data

    def get_before_template_context(self, request, object_id):
        return {
            "object": self.obj,
            "perms_lacking": self.perms_lacking,
            "protected": self.protected,
            "has_links": SiteLink.objects.filter(page=self.obj).exists(),
        }


DELETE_PAGE_DIALOG = {
    "title": "Удалить страницу",
    "form_submit_text": "Удалить страницу",
    "form_class": DeletePageDialogForm,
}


@admin.register(ContentFile)
class ContentFileAdmin(ModelAdmin):
    class Media:
        js = ("admin/admin_confirmation_dialog.js",)

    form = ContentFileForm
    list_display = ("preview", "original_name", "created_at", "download")
    list_display_links = ("original_name",)
    search_fields = ("original_name",)
    actions = None

    def get_list_display(self, request):
        if self.has_delete_permission(request):
            return ("preview", "original_name", "created_at", "file_actions")
        return self.list_display

    image_types = IMAGE_MIME_TYPES

    def get_urls(self):
        return [
            path(
                "<int:object_id>/preview/",
                self.admin_site.admin_view(self.preview_file),
                name="content_contentfile_preview",
            ),
            path(
                "<int:object_id>/table-sheet/<int:position>/",
                self.admin_site.admin_view(self.preview_table_sheet),
                name="content_contentfile_table_sheet",
            ),
            path(
                "<int:object_id>/download/",
                self.admin_site.admin_view(self.download_file),
                name="content_contentfile_download",
            ),
            path(
                "<int:object_id>/delete-dialog/",
                self.admin_site.admin_view(self.delete_file_dialog),
                name="content_contentfile_delete_dialog",
            ),
            path(
                "upload-inline/",
                self.admin_site.admin_view(self.upload_inline),
                name="content_contentfile_upload_inline",
            ),
            *super().get_urls(),
        ]

    def upload_inline(self, request):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_add_permission(request) or not self.has_view_permission(
            request
        ):
            raise PermissionDenied
        form = ContentFileForm(request.POST, request.FILES)
        if not form.is_valid():
            return JsonResponse(
                {
                    "error": " ".join(
                        str(e) for errors in form.errors.values() for e in errors
                    )
                },
                status=400,
            )
        obj = form.save(commit=False)
        obj.original_name = form.cleaned_data["file"].name
        obj.name = obj.original_name
        if (
            request.POST.get("kind") == "image"
            and Path(obj.original_name).suffix.lower() not in IMAGE_EXTENSIONS
        ):
            return JsonResponse(
                {"error": "Выберите изображение PNG, JPEG, WebP, GIF или SVG."},
                status=400,
            )
        if (
            request.POST.get("kind") == "table"
            and Path(obj.original_name).suffix.lower() not in TABLE_EXTENSIONS
        ):
            return JsonResponse(
                {"error": "Для таблицы выберите файл XLSX или CSV."}, status=400
            )
        try:
            with transaction.atomic():
                obj.save()
                self.log_addition(request, obj, [{"added": {}}])
        except Exception:
            self.cleanup_failed_upload(obj)
            raise
        return JsonResponse({"id": obj.pk, "name": obj.original_name})

    @staticmethod
    def cleanup_failed_upload(obj):
        if not obj.file or not obj.file._committed:
            return
        connection = transaction.get_connection()
        if connection.in_atomic_block and connection.needs_rollback:
            logger.warning(
                "Не удалось проверить файл после ошибки загрузки; выполните сверку хранилища."
            )
            return
        try:
            referenced = ContentFile.objects.filter(file=obj.file.name).exists()
        except DatabaseError:
            logger.warning(
                "Не удалось проверить файл после ошибки загрузки; выполните сверку хранилища."
            )
            return
        if not referenced:
            delete_content_file(obj.file.storage, obj.file.name)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except Exception:
            obj = getattr(request, "_new_content_file", None)
            if obj is not None:
                self.cleanup_failed_upload(obj)
            raise

    @action(dialog=DELETE_FILE_DIALOG)
    def delete_file_dialog(self, request, form, object_id):
        response = self.delete_view(request, str(object_id))
        if response.status_code in (301, 302, 303):
            return HttpResponse(headers={"HX-Redirect": response.url})
        refreshed = DeleteFileDialogForm(request=request, object_id=object_id)
        return render(
            request,
            "unfold/helpers/dialog.html",
            {
                "dialog": DELETE_FILE_DIALOG,
                "form": refreshed,
                "form_submit_text": DELETE_FILE_DIALOG["form_submit_text"],
            },
        )

    @admin.display(description="Тип")
    def preview(self, obj):
        extension = "." + obj.file.name.rsplit(".", 1)[-1].lower()
        if extension in self.image_types:
            return format_html(
                '<img class="content-file-preview" src="{}" alt="" loading="lazy">',
                reverse("admin:content_contentfile_preview", args=[obj.pk]),
            )
        if extension in {".mp4", ".webm", ".mov", ".m4v"}:
            icon, label = "movie", "Видео"
        elif extension in {".mp3", ".wav", ".ogg", ".m4a", ".flac"}:
            icon, label = "audio_file", "Аудио"
        elif extension in {".zip", ".7z", ".rar", ".tar", ".gz"}:
            icon, label = "folder_zip", "Архив"
        elif extension in {".xlsx", ".ods", ".csv"}:
            icon, label = "table_chart", "Таблица"
        else:
            icon, label = "description", "Документ"
        return format_html(
            '<span class="content-file-preview material-symbols-outlined" '
            'role="img" aria-label="{}" title="{}">{}</span>',
            label,
            label,
            icon,
        )

    @admin.display(description="Скачать")
    def download(self, obj):
        return self._file_buttons(obj)

    @admin.display(description="Действия")
    def file_actions(self, obj):
        return self._file_buttons(obj, include_delete=True)

    def _file_buttons(self, obj, include_delete=False):
        return mark_safe(
            render_to_string(
                "admin/content/contentfile/download_button.html",
                {
                    "download_url": reverse(
                        "admin:content_contentfile_download", args=[obj.pk]
                    ),
                    "button_attrs": {"aria-label": f"Скачать {obj.original_name}"},
                    "delete_url": reverse(
                        "admin:content_contentfile_delete", args=[obj.pk]
                    )
                    if include_delete
                    else None,
                    "delete_attrs": {
                        "aria-label": f"Удалить {obj.original_name}",
                        "hx-get": reverse(
                            "admin:content_contentfile_delete_dialog", args=[obj.pk]
                        ),
                        "hx-target": "#modal-content",
                        "hx-select": "#dialog",
                        "x-on:htmx:after-on-load": "openModal = true",
                    }
                    if include_delete
                    else {},
                },
            )
        )

    def download_file(self, request, object_id):
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = get_object_or_404(ContentFile, pk=object_id)
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        try:
            response = FileResponse(
                obj.file.open("rb"),
                as_attachment=True,
                filename=obj.original_name,
                content_type="application/octet-stream",
            )
        except FileNotFoundError:
            raise Http404 from None
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    def preview_file(self, request, object_id):
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = get_object_or_404(ContentFile, pk=object_id)
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        extension = "." + obj.file.name.rsplit(".", 1)[-1].lower()
        content_type = self.image_types.get(extension)
        if not content_type:
            raise Http404
        try:
            response = FileResponse(obj.file.open("rb"), content_type=content_type)
        except FileNotFoundError:
            raise Http404 from None
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = image_content_security_policy(
            content_type
        )
        response["Cache-Control"] = "private, no-store"
        return response

    def preview_table_sheet(self, request, object_id, position):
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        if not self.has_view_permission(request):
            raise PermissionDenied
        obj = get_object_or_404(ContentFile, pk=object_id)
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        sheet = get_object_or_404(
            ContentTableSheet,
            file=obj,
            version=TABLE_RENDER_VERSION,
            position=position,
        )
        return table_sheet_response(sheet)

    def get_readonly_fields(self, request, obj=None):
        return ("created_at", "file_name") if obj else ()

    def get_fields(self, request, obj=None):
        return ("file_name", "created_at") if obj else ("file",)

    @admin.display(description="Файл")
    def file_name(self, obj):
        return obj.original_name

    def save_model(self, request, obj, form, change):
        if not change:
            obj.original_name = form.cleaned_data["file"].name
            obj.name = obj.original_name
            request._new_content_file = obj
        super().save_model(request, obj, form, change)

    def delete_model(self, request, obj):
        storage, name = obj.file.storage, obj.file.name
        super().delete_model(request, obj)
        transaction.on_commit(lambda: delete_content_file(storage, name))


class SiteImageSelectWidget(UnfoldAdminSelect2Widget):
    template_name = "admin/content/sitesettings/image_select.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["image_formats"] = ",".join(sorted(IMAGE_EXTENSIONS))
        return context


class SiteSettingsForm(forms.ModelForm):
    settings_revision = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = SiteSettings
        fields = (
            "name",
            "title",
            "logo",
            "favicon",
            "privacy_operator",
            "privacy_contact",
        )
        widgets = {
            "logo": SiteImageSelectWidget,
            "favicon": SiteImageSelectWidget,
        }
        help_texts = {
            "name": "Название показывается рядом с логотипом и в заголовках страниц.",
            "title": "Титул показывается на главной странице и на страницах входа и регистрации.",
            "privacy_operator": "Укажите ФИО или название оператора и его адрес. Эти сведения появятся в политике и согласии.",
            "privacy_contact": "Укажите email, ссылку или другие контактные данные. Чтобы вернуть стандартный текст, очистите поле и сохраните настройки.",
            "logo": "Выберите изображение из файлов сайта или загрузите новое.",
            "favicon": "Во вкладке браузера используется выбранное изображение или стандартная иконка, если файл не выбран.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("settings_revision", settings_revision(self.instance))
        if not self.initial.get("privacy_contact"):
            self.initial["privacy_contact"] = self.instance.default_privacy_contact
        if not self.initial.get("privacy_operator"):
            self.initial["privacy_operator"] = self.instance.default_privacy_operator
        image_filter = Q()
        for extension in IMAGE_EXTENSIONS:
            image_filter |= Q(original_name__iendswith=extension)
        for field in ("logo", "favicon"):
            self.fields[field].queryset = ContentFile.objects.filter(image_filter)
            self.fields[field].empty_label = "Выберите изображение"

    def clean_privacy_contact(self):
        contact = self.cleaned_data["privacy_contact"]
        return "" if contact == self.instance.default_privacy_contact else contact

    def clean_privacy_operator(self):
        operator = self.cleaned_data["privacy_operator"]
        return "" if operator == self.instance.default_privacy_operator else operator

    def clean(self):
        data = super().clean()
        if self.instance.pk and data.get("settings_revision") != settings_revision(
            self.instance
        ):
            self.add_error(
                None,
                "Настройки сайта или ссылки изменились. Обновите страницу перед сохранением; введённые данные сохранены в форме.",
            )
        for field in ("logo", "favicon"):
            asset = data.get(field)
            if (
                asset
                and Path(asset.original_name).suffix.lower() not in IMAGE_EXTENSIONS
            ):
                self.add_error(
                    field, "Выберите изображение PNG, JPEG, WebP, GIF или SVG."
                )
        return data


class SiteLinkForm(forms.ModelForm):
    class Meta:
        model = SiteLink
        fields = ("title", "page", "url", "position", "visible")
        help_texts = {
            "url": "Любой адрес http:// или https://.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["page"].empty_label = "Выберите страницу"

    def clean(self):
        data = super().clean()
        page, url = data.get("page"), data.get("url", "").strip()
        if (
            not page
            and not url
            and self.instance.pk
            and not self.instance.page_id
            and not self.instance.url
        ):
            return data
        if bool(page) == bool(url):
            raise ValidationError("Выберите страницу или укажите адрес ссылки.")
        if url:
            if any(ord(char) < 32 or ord(char) == 127 for char in url):
                raise ValidationError("Адрес ссылки содержит недопустимые символы.")
            if url.startswith("/") and not url.startswith("//") and "\\" not in url:
                pass
            else:
                URLValidator(schemes=["http", "https"])(url)
            data["url"] = url
        return data


class SiteLinkInline(StackedInline):
    model = SiteLink
    form = SiteLinkForm
    template = "admin/content/sitesettings/link_inline.html"
    extra = 0
    placement = None
    ordering_field = "position"
    collapsible = True

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm(
            "content.view_sitesettings"
        ) or request.user.has_perm("content.change_sitesettings")

    def has_add_permission(self, request, obj=None):
        return request.user.has_perm("content.change_sitesettings")

    def has_change_permission(self, request, obj=None):
        return self.has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self.has_add_permission(request, obj)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(placement=self.placement)

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        placement = self.placement

        class PlacedFormSet(formset):
            @classmethod
            def get_default_prefix(cls):
                return f"{placement}_links"

            def save_new(self, form, commit=True):
                instance = super().save_new(form, commit=False)
                instance.placement = placement
                if commit:
                    instance.save()
                return instance

        if not request.user.has_perm("content.view_page") and not request.user.has_perm(
            "content.change_page"
        ):

            class LimitedPageForm(PlacedFormSet.form):
                def __init__(self, *args, **form_kwargs):
                    super().__init__(*args, **form_kwargs)
                    self.fields["page"].queryset = Page.objects.filter(
                        pk=self.instance.page_id
                    )
                    self.fields["page"].disabled = True

            PlacedFormSet.form = LimitedPageForm
        return PlacedFormSet


class HeaderLinkInline(SiteLinkInline):
    placement = SiteLink.Placement.HEADER
    verbose_name_plural = "Ссылки в шапке"


class FooterLinkInline(SiteLinkInline):
    placement = SiteLink.Placement.FOOTER
    verbose_name_plural = "Ссылки в футере"


@admin.register(SiteSettings)
class SiteSettingsAdmin(ModelAdmin):
    form = SiteSettingsForm
    change_form_template = "admin/content/sitesettings/change_form.html"
    fieldsets = (
        ("Основные настройки", {"fields": ("name", "title", "logo", "favicon")}),
        ("Персональные данные", {"fields": ("privacy_operator", "privacy_contact")}),
    )
    inlines = (HeaderLinkInline, FooterLinkInline)
    save_on_top = False

    @method_decorator(csrf_protect)
    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        # Keep settings, both link formsets and their revision in one snapshot.
        with transaction.atomic():
            SiteSettings.objects.select_for_update().filter(pk=1).first()
            response = super().changeform_view(
                request, object_id, form_url, extra_context
            )
            if hasattr(response, "render"):
                response.render()
            return response

    class Media:
        css = {"all": ("admin/editors/editor.css", "admin/editors/site_settings.css")}
        js = ("admin/editors/schema_controls.js", "admin/editors/site_settings.js")

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if request.user.has_perm("content.view_contentfile"):
            return form

        class LimitedFileForm(form):
            def __init__(self, *args, **form_kwargs):
                super().__init__(*args, **form_kwargs)
                for field in ("logo", "favicon"):
                    self.fields[field].queryset = self.fields[field].queryset.filter(
                        pk=getattr(self.instance, f"{field}_id", None)
                    )
                    self.fields[field].disabled = True

        return LimitedFileForm

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def response_change(self, request, obj):
        response = super().response_change(request, obj)
        if "_save" in request.POST:
            return redirect("admin:content_sitesettings_change", obj.pk)
        return response


class PageForm(forms.ModelForm):
    title = forms.CharField(
        label="Заголовок", max_length=255, widget=UnfoldAdminTextInputWidget
    )
    login_required = forms.BooleanField(
        label="Только для авторизованных", required=False, widget=UnfoldBooleanWidget
    )
    version_revision = forms.IntegerField(widget=forms.HiddenInput, required=False)
    blocks = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Page
        fields = ("slug", "title", "login_required")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "slug" in self.fields:
            self.fields["slug"].widget.template_name = "content/widgets/page_slug.html"
            self.fields["slug"].help_text = "При публикации новый адрес заменит старый."
        if self.instance.pk:
            draft = self.instance.versions.filter(state=PageVersion.State.DRAFT).first()
            if draft:
                self.initial.update(
                    title=draft.title,
                    login_required=draft.login_required,
                    version_revision=self.instance.revision,
                    blocks=json.dumps(serialize_blocks(draft), ensure_ascii=False),
                )

    def clean_blocks(self):
        value = self.cleaned_data["blocks"]
        if not value:
            draft = (
                self.instance.versions.filter(state=PageVersion.State.DRAFT).first()
                if self.instance.pk
                else None
            )
            return serialize_blocks(draft)
        return validate_blocks(value, table_cache=getattr(self, "table_cache", None))

    def clean_version_revision(self):
        revision = self.cleaned_data["version_revision"]
        if self.instance.pk and revision != self.instance.revision:
            raise ValidationError(
                "Страница уже изменена. Обновите её и повторите изменения."
            )
        return revision

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        if (
            Page.objects.filter(published_slug=slug)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise ValidationError("Этот адрес используется опубликованной страницей.")
        return slug


@admin.register(Page)
class PageAdmin(ModelAdmin):
    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        cache = request.__dict__.setdefault("_content_table_cache", {})

        class RequestPageForm(form):
            table_cache = cache

        return RequestPageForm

    form = PageForm
    change_form_template = "admin/content/page/change_form.html"
    list_display = ("page_title", "address", "publication_status")
    list_display_links = ("page_title",)
    search_fields = ("_list_title", "_list_address")
    actions = None

    def get_queryset(self, request):
        versions = PageVersion.objects.filter(page_id=OuterRef("pk"))
        draft_title = versions.filter(state=PageVersion.State.DRAFT).values("title")[:1]
        queryset = super().get_queryset(request)
        return queryset.annotate(
            _list_title=Coalesce(
                Subquery(draft_title), "slug", output_field=CharField()
            ),
            _list_address=Case(
                When(is_home=True, then=Value("/")),
                default=Concat(
                    Value("/info/"),
                    Coalesce("published_slug", "slug"),
                    Value("/"),
                    output_field=CharField(),
                ),
                output_field=CharField(),
            ),
            _list_published=Exists(versions.filter(state=PageVersion.State.PUBLISHED)),
        )

    @admin.display(description="Страница", ordering="_list_title")
    def page_title(self, obj):
        return obj._list_title

    @property
    def media(self):
        return (
            super().media
            + UnfoldAdminSelect2Widget().media
            + WysiwygWidget().media
            + forms.Media(
                css={
                    "all": (
                        "admin/editors/editor.css",
                        "admin/editors/content_blocks.css",
                    )
                },
                js=(
                    "admin/admin_confirmation_dialog.js",
                    "admin/editors/schema_controls.js",
                    "site/content_tables.js",
                    "admin/editors/content_blocks.js",
                ),
            )
        )

    def response_add(self, request, obj, post_url_continue=None):
        response = super().response_add(request, obj, post_url_continue)
        if (
            "_save" in request.POST
            and "_popup" not in request.POST
            and self.has_change_permission(request, obj)
        ):
            return redirect("admin:content_page_change", obj.pk)
        return response

    def response_change(self, request, obj):
        response = super().response_change(request, obj)
        if (
            "_save" in request.POST
            and "_popup" not in request.POST
            and self.has_change_permission(request, obj)
        ):
            return redirect("admin:content_page_change", obj.pk)
        return response

    def get_urls(self):
        return [
            path(
                "<int:object_id>/delete-dialog/",
                self.admin_site.admin_view(self.delete_page_dialog),
                name="content_page_delete_dialog",
            ),
            path(
                "preview/",
                self.admin_site.admin_view(self.preview_page),
                name="content_page_preview",
            ),
            path(
                "<int:object_id>/copy-blocks/",
                self.admin_site.admin_view(self.copy_blocks),
                name="content_page_copy_blocks",
            ),
            *super().get_urls(),
        ]

    @action(dialog=DELETE_PAGE_DIALOG)
    def delete_page_dialog(self, request, form, object_id):
        response = self.delete_view(request, str(object_id))
        if response.status_code in (301, 302, 303):
            return HttpResponse(headers={"HX-Redirect": response.url})
        refreshed = DeletePageDialogForm(request=request, object_id=object_id)
        return render(
            request,
            "unfold/helpers/dialog.html",
            {
                "dialog": DELETE_PAGE_DIALOG,
                "form": refreshed,
                "form_submit_text": DELETE_PAGE_DIALOG["form_submit_text"],
            },
        )

    def copy_blocks(self, request, object_id):
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        page = get_object_or_404(Page, pk=object_id)
        if not self.has_change_permission(request, page):
            raise PermissionDenied
        draft = get_object_or_404(page.versions, state=PageVersion.State.DRAFT)
        blocks = serialize_blocks(draft)
        if any(block["file_id"] for block in blocks) and not request.user.has_perm(
            "content.view_contentfile"
        ):
            raise PermissionDenied
        return JsonResponse({"blocks": blocks})

    def preview_page(self, request):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not (
            self.has_add_permission(request) or self.has_change_permission(request)
        ):
            raise PermissionDenied
        table_cache = {}
        try:
            items = validate_blocks(
                request.POST.get("blocks", "[]"), table_cache=table_cache
            )
        except ValidationError as error:
            return HttpResponse(" ".join(error.messages), status=400)
        festival_ids = {item["festival_id"] for item in items if item["festival_id"]}
        if festival_ids - set(
            managed_festivals(request.user)
            .filter(pk__in=festival_ids)
            .values_list("pk", flat=True)
        ):
            raise PermissionDenied
        if any(item["file_id"] for item in items) and not request.user.has_perm(
            "content.view_contentfile"
        ):
            raise PermissionDenied
        blocks = [PageBlock(**item) for item in items]
        return render(
            request,
            "content/page.html",
            {
                "version": {
                    "title": request.POST.get("title", ""),
                    "page": {"is_home": request.POST.get("preview_is_home") == "1"},
                },
                "blocks": prepare_blocks(
                    blocks, request.user, table_cache=table_cache, preview=True
                ),
                "preview": True,
            },
        )

    def get_readonly_fields(self, request, obj=None):
        fields = ("publication_status", "published_address")
        return (*fields, "address") if obj and obj.is_home else fields

    def get_fields(self, request, obj=None):
        address = "address" if obj and obj.is_home else "slug"
        fields = ["title", address, "login_required", "publication_status"]
        if obj and obj.versions.filter(state=PageVersion.State.PUBLISHED).exists():
            fields.append("published_address")
        return (*fields, "version_revision", "blocks")

    @admin.display(description="Адрес", ordering="_list_address")
    def address(self, obj):
        return "/" if obj.is_home else f"/info/{obj.published_slug or obj.slug}/"

    @admin.display(description="Опубликованный адрес")
    def published_address(self, obj):
        return "/" if obj.is_home else f"/info/{obj.published_slug}/"

    @admin.display(description="Статус", ordering="_list_published")
    def publication_status(self, obj):
        if not obj or not obj.pk:
            return "Черновик"
        published = obj.versions.filter(state=PageVersion.State.PUBLISHED).first()
        if not published:
            return "Черновик"
        if self.has_unpublished_changes(obj, published):
            return "Опубликована. Есть неопубликованные изменения."
        return "Опубликована"

    @staticmethod
    def has_unpublished_changes(page, published):
        draft = page.versions.filter(state=PageVersion.State.DRAFT).first()
        return bool(
            draft
            and (
                draft.title != published.title
                or draft.login_required != published.login_required
                or (not page.is_home and page.slug != page.published_slug)
                or serialize_blocks(draft) != serialize_blocks(published)
            )
        )

    def has_delete_permission(self, request, obj=None):
        return not (obj and obj.is_home) and super().has_delete_permission(request, obj)

    @method_decorator(csrf_protect)
    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST":
            current = (
                get_object_or_404(Page, pk=object_id) if object_id is not None else None
            )
            if not (
                self.has_change_permission(request, current)
                if current is not None
                else self.has_add_permission(request)
            ):
                raise PermissionDenied
            table_cache = request.__dict__.setdefault("_content_table_cache", {})
            submitted_blocks = []
            if not (
                current
                and any(
                    key in request.POST for key in ("_discard_changes", "_unpublish")
                )
            ):
                value = request.POST.get("blocks", "").strip()
                if not value and current:
                    draft = current.versions.filter(
                        state=PageVersion.State.DRAFT
                    ).first()
                    value = serialize_blocks(draft)
                if value:
                    try:
                        submitted_blocks = validate_blocks(
                            value,
                            table_cache=table_cache,
                            authorize=lambda blocks: self.require_block_permissions(
                                request, blocks
                            ),
                        )
                    except ValidationError:
                        pass  # The form reports validation errors normally.
            request._prepared_content_tables = {}
            if "_publish" in request.POST:
                for file_id in {
                    block["file_id"]
                    for block in submitted_blocks
                    if block["kind"] == "table"
                }:
                    asset = ContentFile.objects.filter(pk=file_id).first()
                    if asset:
                        try:
                            prepared = prepare_table_sheets(asset, table_cache)
                        except ValidationError:
                            continue
                        request._prepared_content_tables[file_id] = (asset, prepared)
            changes_address = (
                current is None
                or any(
                    key in request.POST
                    for key in ("_publish", "_discard_changes", "_unpublish")
                )
                or (not current.is_home and request.POST.get("slug") != current.slug)
            )
            with transaction.atomic():
                if (
                    changes_address
                    and transaction.get_connection().vendor == "postgresql"
                ):
                    # Serialize address changes even if the home page is absent.
                    with transaction.get_connection().cursor() as cursor:
                        cursor.execute(
                            "SELECT pg_advisory_xact_lock(%s)", [0x524946455354]
                        )
                page = (
                    get_object_or_404(Page.objects.select_for_update(), pk=object_id)
                    if object_id is not None
                    else None
                )
                if page and (
                    "_discard_changes" in request.POST or "_unpublish" in request.POST
                ):
                    return self.change_publication(request, page)
                self.require_block_permissions(request, submitted_blocks)
                return super().changeform_view(
                    request,
                    object_id,
                    form_url,
                    self.page_context(request, page, extra_context),
                )
        page = get_object_or_404(Page, pk=object_id) if object_id else None
        return super().changeform_view(
            request,
            object_id,
            form_url,
            self.page_context(request, page, extra_context),
        )

    def page_context(self, request, page, extra_context):
        published = (
            page.versions.filter(state=PageVersion.State.PUBLISHED).first()
            if page
            else None
        )
        return {
            **(extra_context or {}),
            "page_is_published": bool(published),
            "page_has_changes": bool(
                published and self.has_unpublished_changes(page, published)
            ),
            "can_unpublish_page": bool(
                published and self.has_change_permission(request, page)
            ),
            "content_files": ContentFile.objects.all()
            if request.user.has_perm("content.view_contentfile")
            else ContentFile.objects.none(),
            "content_festivals": managed_festivals(request.user).prefetch_related(
                "application_templates"
            ),
            "image_formats": ",".join(sorted(IMAGE_EXTENSIONS)),
            "table_formats": ",".join(sorted(TABLE_EXTENSIONS)),
            "content_text_widget": WysiwygWidget().render("page_block_text", ""),
            "can_upload_content_file": request.user.has_perm("content.add_contentfile")
            and request.user.has_perm("content.view_contentfile"),
            "content_page_sources": Page.objects.filter(
                versions__state=PageVersion.State.DRAFT
            ).exclude(pk=page.pk if page else None)
            if self.has_change_permission(request)
            else Page.objects.none(),
        }

    def change_publication(self, request, page):
        if not self.has_change_permission(request, page):
            raise PermissionDenied
        if request.POST.get("version_revision") != str(page.revision):
            self.message_user(
                request,
                "Страница уже изменена. Обновите её и повторите действие.",
                messages.ERROR,
            )
            return redirect("admin:content_page_change", page.pk)
        published = get_object_or_404(page.versions, state=PageVersion.State.PUBLISHED)
        if "_discard_changes" in request.POST:
            if not page.is_home:
                page.slug = page.published_slug
            draft, _ = PageVersion.objects.update_or_create(
                page=page,
                state=PageVersion.State.DRAFT,
                defaults={
                    "title": published.title,
                    "login_required": published.login_required,
                },
            )
            replace_blocks(draft, serialize_blocks(published))
            message = "Неопубликованные изменения отменены."
        else:
            published.delete()
            page.published_slug = None
            message = "Страница снята с публикации."
        page.revision += 1
        page.save(update_fields=["slug", "published_slug", "revision"])
        self.log_change(request, page, message)
        self.message_user(request, message)
        return redirect("admin:content_page_change", page.pk)

    @staticmethod
    def require_block_permissions(request, blocks):
        if any(block["file_id"] for block in blocks) and not request.user.has_perm(
            "content.view_contentfile"
        ):
            raise PermissionDenied
        festival_ids = {
            block["festival_id"] for block in blocks if block["festival_id"]
        }
        allowed_ids = (
            managed_festivals(request.user)
            .filter(pk__in=festival_ids)
            .values_list("pk", flat=True)
        )
        if festival_ids - set(allowed_ids):
            raise PermissionDenied

    def save_model(self, request, obj, form, change):
        self.require_block_permissions(request, form.cleaned_data["blocks"])
        obj.revision += 1
        if "_publish" in request.POST and not obj.is_home:
            obj.published_slug = obj.slug
        obj.save()
        values = {
            "title": form.cleaned_data["title"],
            "login_required": form.cleaned_data["login_required"],
        }
        draft, _ = PageVersion.objects.update_or_create(
            page=obj, state=PageVersion.State.DRAFT, defaults=values
        )
        replace_blocks(draft, form.cleaned_data["blocks"])
        if "_publish" in request.POST:
            for file_id in {
                block["file_id"]
                for block in form.cleaned_data["blocks"]
                if block["kind"] == "table"
            }:
                entry = request._prepared_content_tables.get(file_id)
                if entry:
                    save_table_sheets(*entry)
                else:
                    ensure_table_sheets(
                        ContentFile.objects.get(pk=file_id),
                        request._content_table_cache,
                    )
            published, _ = PageVersion.objects.update_or_create(
                page=obj, state=PageVersion.State.PUBLISHED, defaults=values
            )
            replace_blocks(published, form.cleaned_data["blocks"])
