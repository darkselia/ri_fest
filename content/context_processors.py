from django.db.models import Exists, OuterRef
from django.urls import reverse

from .models import PageVersion, SiteSettings


def site_settings(request):
    match = request.resolver_match
    if (
        match
        and "admin" in match.namespaces
        and match.url_name != "content_page_preview"
    ):
        return {}
    settings = SiteSettings.objects.filter(pk=1).first()
    if not settings:
        settings = SiteSettings()
        return {
            "site_settings": settings,
            "content_site_name": settings.name,
            "site_header_links": [],
            "site_footer_columns": [],
        }
    published = PageVersion.objects.filter(
        page_id=OuterRef("page_id"), state=PageVersion.State.PUBLISHED
    )
    links = {"header": [], "footer": []}
    for link in (
        settings.links.filter(visible=True)
        .select_related("page")
        .annotate(page_published=Exists(published))
    ):
        if link.page_id:
            if not link.page_published:
                continue
            url = (
                reverse("home")
                if link.page.is_home
                else reverse("content_page", args=[link.page.published_slug])
            )
        elif link.url:
            url = link.url
        else:
            continue
        links[link.placement].append(
            {
                "title": link.title,
                "url": url,
            }
        )
    footer = links["footer"]
    column_count = min(3, len(footer))
    columns = []
    if column_count:
        size, extra = divmod(len(footer), column_count)
        start = 0
        for index in range(column_count):
            end = start + size + (index < extra)
            columns.append(footer[start:end])
            start = end
    return {
        "site_settings": settings,
        "content_site_name": settings.name,
        "site_header_links": links["header"],
        "site_footer_columns": columns,
    }
