from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.views import LogoutView
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import include, path
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language
from django.views.decorators.http import require_http_methods, require_POST
from django.views.generic import RedirectView, TemplateView
from django.views.i18n import JavaScriptCatalog

from content.views import (
    content_file,
    file_table_sheet,
    page_file,
    page_view,
    site_image,
    table_sheet,
)


class AdminJavaScriptCatalog(JavaScriptCatalog):
    def get_catalog(self):
        catalog = super().get_catalog()
        if (get_language() or "").startswith("ru"):
            # Django 6.1's Russian catalog lacks these new timezone messages.
            for direction, description in (
                ("ahead", "опережает его"),
                ("behind", "отстаёт от него"),
            ):
                key = (
                    "Note: Enter times in the %(timezone)s timezone. "
                    f"(You are %(offset)s hour {direction}.)"
                )
                catalog[key] = [
                    "Примечание: вводите время в часовом поясе %(timezone)s. "
                    f"Ваше время {description} на %(offset)s {unit}."
                    for unit in ("час", "часа", "часов", "часа")
                ]
        return catalog


@require_POST
def admin_festival_preference(request):
    request.user.hide_archived_festivals = "hide_archived_festivals" in request.POST
    request.user.save(update_fields=["hide_archived_festivals"])
    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = "admin:index"
    return redirect(next_url)


@require_http_methods(["GET", "POST"])
def admin_team_preference(request):
    from festivals.models import OrganizerTeam

    if not request.user.is_superuser:
        raise PermissionDenied
    teams = OrganizerTeam.objects.select_related("group").order_by("group__name")
    if request.method == "POST":
        selected = request.POST.getlist("hidden_teams")
        if any(not value.isdecimal() for value in selected):
            raise PermissionDenied
        selected_ids = {int(value) for value in selected}
        if selected_ids != set(
            teams.filter(pk__in=selected_ids).values_list("pk", flat=True)
        ):
            raise PermissionDenied
        request.user.hidden_teams.set(selected_ids)
        return redirect("admin_team_preference")
    hidden = set(request.user.hidden_teams.values_list("pk", flat=True))
    return TemplateResponse(
        request,
        "admin/team_preference.html",
        {
            **admin.site.each_context(request),
            "title": "Видимость групп",
            "teams": [(team, team.pk in hidden) for team in teams],
        },
    )


urlpatterns = [
    path("", page_view, name="home"),
    path(
        "guide/",
        TemplateView.as_view(template_name="content/guide.html"),
        name="guide",
    ),
    path(
        "guide/organizers/",
        staff_member_required(
            TemplateView.as_view(
                template_name="content/organizer_guide.html",
                extra_context={"organizers": True},
            ),
            login_url="accounts:login",
        ),
        name="organizer_guide",
    ),
    path(
        "privacy/",
        TemplateView.as_view(template_name="content/privacy_policy.html"),
        name="privacy_policy",
    ),
    path(
        "privacy/consent/",
        TemplateView.as_view(template_name="content/privacy_consent.html"),
        name="privacy_consent",
    ),
    path("site-image/<str:kind>/", site_image, name="site_image"),
    path("info/files/<int:file_id>/", content_file, name="content_file"),
    path(
        "info/files/<int:file_id>/sheets/<int:position>/",
        file_table_sheet,
        name="content_file_table_sheet",
    ),
    path(
        "info/table/<int:page_id>/<int:block_id>/<int:position>/",
        table_sheet,
        name="content_table_sheet",
    ),
    path(
        "admin/team-preference/",
        admin.site.admin_view(admin_team_preference),
        name="admin_team_preference",
    ),
    path("info/<slug:slug>/", page_view, name="content_page"),
    path(
        "info/files/<int:page_id>/<int:block_id>/", page_file, name="content_page_file"
    ),
    path("", include("accounts.urls")),
    path("account/notifications/", include("notifications.urls")),
    path("account/applications/", include("applications.urls")),
    path(
        "admin/login/",
        RedirectView.as_view(pattern_name="accounts:login", query_string=True),
    ),
    path("admin/logout/", LogoutView.as_view()),
    path(
        "admin/festival-preference/",
        admin.site.admin_view(admin_festival_preference),
        name="admin_festival_preference",
    ),
    path(
        "admin/jsi18n/",
        admin.site.admin_view(
            AdminJavaScriptCatalog.as_view(packages=["django.contrib.admin"])
        ),
    ),
    path("admin/", admin.site.urls),
]
