from pathlib import Path

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_safe

from applications.models import Application
from festivals.access import visible_festivals
from festivals.models import Festival
from festivals.services import get_effective_status

from .blocks import HTML_CLEANER, IMAGE_EXTENSIONS
from .models import PageBlock, PageVersion, SiteSettings
from .tables import read_table


def prepare_blocks(blocks, user):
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
                block.table = read_table(block.file)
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
            block.application_count = (
                0
                if status == Festival.Status.ARCHIVED
                else Application.objects.filter(
                    festival=block.festival, status=Application.Status.ACTIVE
                ).count()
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
    try:
        from mimetypes import guess_type
        from pathlib import Path

        is_image = (
            block.kind in ("image", "festival")
            and Path(block.file.file.name).suffix.lower() in IMAGE_EXTENSIONS
        )
        response = FileResponse(
            block.file.file.open("rb"),
            as_attachment=not is_image,
            filename=block.file.original_name,
            content_type=guess_type(block.file.file.name)[0]
            if is_image
            else "application/octet-stream",
        )
    except FileNotFoundError:
        raise Http404 from None
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Cache-Control"] = "private, no-store"
    return response


@require_safe
def site_image(request, kind):
    from mimetypes import guess_type
    from pathlib import Path

    if kind not in {"logo", "favicon"}:
        raise Http404
    settings = get_object_or_404(SiteSettings.objects.select_related(kind), pk=1)
    asset = getattr(settings, kind)
    if not asset or Path(asset.original_name).suffix.lower() not in IMAGE_EXTENSIONS:
        raise Http404
    try:
        response = FileResponse(
            asset.file.open("rb"), content_type=guess_type(asset.original_name)[0]
        )
    except FileNotFoundError:
        raise Http404 from None
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Cache-Control"] = "no-cache"
    return response
