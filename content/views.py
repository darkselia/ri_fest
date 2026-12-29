from pathlib import Path

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_safe

from applications.models import Application
from applications.services import can_submit_application
from festivals.access import visible_festivals
from festivals.models import Festival
from festivals.services import get_effective_status

from .blocks import HTML_CLEANER
from .formats import IMAGE_EXTENSIONS, IMAGE_MIME_TYPES, image_content_security_policy
from .models import ContentTableSheet, PageBlock, PageVersion, SiteSettings
from .table_cache import TABLE_RENDER_VERSION, ensure_table_sheets
from .tables import read_table_cached


def prepare_blocks(blocks, user, *, table_cache=None, preview=False):
    if table_cache is None:
        table_cache = {}
    prepared = []
    for block in blocks:
        if not block.visible:
            continue
        if block.kind in ("text", "festival"):
            block.rendered_text = mark_safe(HTML_CLEANER.clean(block.text))
        if block.kind == "file" and block.file_id:
            extension = Path(block.file.original_name).suffix.lstrip(".").upper()
            block.file_type = extension if 0 < len(extension) <= 5 else "ФАЙЛ"
            try:
                block.file_size = block.file.file.size
            except OSError:
                block.file_size = None
        if block.kind == "table":
            try:
                if preview:
                    block.table = read_table_cached(block.file, table_cache)
                ensure_table_sheets(block.file, table_cache)
                sheets = ContentTableSheet.objects.filter(
                    file_id=block.file_id, version=TABLE_RENDER_VERSION
                )
                block.table_sheets = [
                    {
                        **sheet,
                        "url": (
                            reverse(
                                "admin:content_contentfile_table_sheet",
                                args=[block.file_id, sheet["position"]],
                            )
                            if preview
                            else reverse(
                                "content_file_table_sheet",
                                args=[block.file_id, sheet["position"]],
                            )
                        ),
                    }
                    for sheet in sheets.values("position", "title")
                ]
                block.table_first_html = (
                    sheets.filter(position=0).values_list("html", flat=True).first()
                )
            except ValidationError:
                block.table_error = True
        if block.kind == "festival":
            if (
                not block.festival
                or not visible_festivals(user).filter(pk=block.festival_id).exists()
            ):
                continue
            status = get_effective_status(block.festival)
            if status == Festival.Status.DRAFT:
                continue
            if status == Festival.Status.ARCHIVED:
                block.festival_status = "Фестиваль завершён"
            elif status == Festival.Status.OPEN:
                block.festival_status = "Открыт приём анкет"
            else:
                block.festival_status = Festival.Status(status).label
            block.festival_archived = status == Festival.Status.ARCHIVED
            block.festival_running = status == Festival.Status.RUNNING
            block.can_apply = can_submit_application(block.festival)
            if block.count_template_id:
                block.application_count = Application.objects.filter(
                    festival=block.festival,
                    template_id=block.count_template_id,
                    status=(
                        Application.Status.ARCHIVED
                        if block.festival_archived
                        else Application.Status.ACTIVE
                    ),
                ).count()
                if block.festival_archived:
                    count = block.application_count
                    block.participant_word = (
                        "участником"
                        if count % 10 == 1 and count % 100 != 11
                        else "участниками"
                    )
        prepared.append(block)
    return prepared


def page_view(request, slug=None):
    versions = PageVersion.objects.filter(
        state=PageVersion.State.PUBLISHED, page__is_home=slug is None
    )
    if slug is not None:
        versions = versions.filter(page__published_slug=slug)
    published_blocks = PageBlock.objects.filter(version__in=versions).select_related(
        "version__page", "file", "festival"
    )
    is_guest = not request.user.is_authenticated
    if is_guest:
        published_blocks = published_blocks.filter(version__login_required=False)

    for _ in range(2):
        # The join reads the access policy and block data in the same SQL snapshot.
        blocks = list(published_blocks.all())
        if blocks:
            version = blocks[0].version
            break
        version = (
            versions.select_related("page")
            .annotate(
                has_blocks=Exists(PageBlock.objects.filter(version_id=OuterRef("pk")))
            )
            .first()
        )
        if version is None:
            if slug is None:
                return render(request, "pages/home.html")
            raise Http404
        if not version.has_blocks or (is_guest and version.login_required):
            break
    else:
        # A publication acquired blocks between the reads. Retry on a new request.
        return HttpResponse(
            "Страница обновляется. Попробуйте открыть её снова.",
            status=503,
            headers={"Retry-After": "1", "Cache-Control": "no-store"},
        )

    if version.login_required and is_guest:
        return redirect_to_login(request.get_full_path())
    return render(
        request,
        "content/page.html",
        {"version": version, "blocks": prepare_blocks(blocks, request.user)},
    )


@require_safe
def file_table_sheet(request, file_id, position):
    blocks = PageBlock.objects.filter(
        file_id=file_id,
        kind=PageBlock.Kind.TABLE,
        visible=True,
        version__state=PageVersion.State.PUBLISHED,
    ).filter(
        Q(version__page__is_home=True) | Q(version__page__published_slug__isnull=False)
    )
    if not request.user.is_authenticated:
        if not blocks.filter(version__login_required=False).exists():
            if blocks.exists():
                return redirect_to_login(request.get_full_path())
            raise Http404
    elif not blocks.exists():
        raise Http404
    sheet = get_object_or_404(
        ContentTableSheet,
        file_id=file_id,
        version=TABLE_RENDER_VERSION,
        position=position,
    )
    return table_sheet_response(sheet)


@require_safe
def table_sheet(request, page_id, block_id, position):
    block = get_object_or_404(
        PageBlock.objects.select_related("version__page"),
        pk=block_id,
        version__page_id=page_id,
        version__state=PageVersion.State.PUBLISHED,
        visible=True,
        kind=PageBlock.Kind.TABLE,
        file__isnull=False,
    )
    if not block.version.page.is_home and block.version.page.published_slug is None:
        raise Http404
    if block.version.login_required and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    sheet = get_object_or_404(
        ContentTableSheet,
        file_id=block.file_id,
        version=TABLE_RENDER_VERSION,
        position=position,
    )
    return table_sheet_response(sheet)


def table_sheet_response(sheet):
    return HttpResponse(
        sheet.html,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )


def page_file(request, page_id, block_id):
    block = get_object_or_404(
        PageBlock.objects.select_related("version__page", "file"),
        pk=block_id,
        version__page_id=page_id,
        version__state=PageVersion.State.PUBLISHED,
        visible=True,
        kind__in=["image", "file", "festival"],
        file__isnull=False,
    )
    if block.version.login_required and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if block.kind == "festival" and not prepare_blocks([block], request.user):
        raise Http404
    return _file_response(block.file, inline=block.kind in ("image", "festival"))


@require_safe
def content_file(request, file_id):
    festivals = visible_festivals(request.user).exclude(status=Festival.Status.DRAFT)
    blocks = (
        PageBlock.objects.select_related("file", "version__page")
        .filter(
            file_id=file_id,
            visible=True,
            version__state=PageVersion.State.PUBLISHED,
        )
        .filter(
            Q(version__page__is_home=True)
            | Q(version__page__published_slug__isnull=False)
        )
        .filter(
            Q(kind__in=["image", "file"])
            | Q(kind="festival", festival_id__in=festivals.values("pk"))
        )
    )
    if not request.user.is_authenticated:
        public = blocks.filter(version__login_required=False)
        if not public.exists():
            if blocks.exists():
                return redirect_to_login(request.get_full_path())
            raise Http404
        blocks = public
    # A download link stays an attachment even when the same image is also displayed.
    image = None
    if request.GET.get("download") != "1":
        image = blocks.filter(kind__in=["image", "festival"]).first()
    block = image or blocks.first()
    if block is None:
        raise Http404
    return _file_response(block.file, inline=image is not None)


def _file_response(asset, *, inline):
    try:
        is_image = inline and Path(asset.file.name).suffix.lower() in IMAGE_EXTENSIONS
        response = FileResponse(
            asset.file.open("rb"),
            as_attachment=not is_image,
            filename=asset.original_name,
            content_type=IMAGE_MIME_TYPES[Path(asset.file.name).suffix.lower()]
            if is_image
            else "application/octet-stream",
        )
    except FileNotFoundError:
        raise Http404 from None
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = image_content_security_policy(
        response["Content-Type"]
    )
    response["Cache-Control"] = "private, no-store"
    return response


@require_safe
def site_image(request, kind):
    from pathlib import Path

    if kind not in {"logo", "favicon"}:
        raise Http404
    settings = get_object_or_404(SiteSettings.objects.select_related(kind), pk=1)
    asset = getattr(settings, kind)
    if not asset or Path(asset.original_name).suffix.lower() not in IMAGE_EXTENSIONS:
        raise Http404
    try:
        response = FileResponse(
            asset.file.open("rb"),
            content_type=IMAGE_MIME_TYPES[Path(asset.original_name).suffix.lower()],
        )
    except FileNotFoundError:
        raise Http404 from None
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = image_content_security_policy(
        response["Content-Type"]
    )
    response["Cache-Control"] = "no-cache"
    return response
