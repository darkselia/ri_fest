from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .access import can_manage_notifications, notification_teams
from .channels import available_channels, selected_channels
from .forms import ChannelsForm, TeamsForm
from .models import OrganizerNotificationPreference


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def preferences(request):
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        teams = notification_teams(user)
        team_ids = list(teams.values_list("pk", flat=True))
        if not can_manage_notifications(user):
            raise PermissionDenied
        channels = available_channels(user)
        preference = OrganizerNotificationPreference.objects.filter(user=user).first()
        initial_channels = selected_channels(user, preference)
        muted_ids = (
            set(preference.muted_teams.values_list("pk", flat=True))
            if preference
            else set()
        )
        channels_form = ChannelsForm(
            channels=channels, initial={"channels": initial_channels}
        )
        teams_form = TeamsForm(
            teams=teams,
            initial={
                "teams": [pk for pk in team_ids if pk not in muted_ids],
                "snapshot": signing.dumps(sorted(team_ids), salt="notifications.teams"),
            },
        )

        if request.method == "POST":
            action = request.POST.get("action")
            if action == "teams" and len(team_ids) > 1:
                teams_form = TeamsForm(request.POST, teams=teams)
                if teams_form.is_valid():
                    try:
                        snapshot = signing.loads(
                            teams_form.cleaned_data["snapshot"],
                            salt="notifications.teams",
                        )
                    except signing.BadSignature:
                        snapshot = None
                    if snapshot != sorted(team_ids):
                        teams_form.add_error(
                            None,
                            "Состав команд изменился. Обновите страницу и проверьте выбор.",
                        )
                    else:
                        preference, _ = (
                            OrganizerNotificationPreference.objects.get_or_create(
                                user=user
                            )
                        )
                        selected = set(
                            teams_form.cleaned_data["teams"].values_list(
                                "pk", flat=True
                            )
                        )
                        preference.muted_teams.remove(*team_ids)
                        preference.muted_teams.add(*(set(team_ids) - selected))
                        messages.success(request, "Настройки команд сохранены.")
                        return redirect("notifications:preferences")
            elif action == "channels" and channels:
                channels_form = ChannelsForm(request.POST, channels=channels)
                if channels_form.is_valid():
                    preference, _ = (
                        OrganizerNotificationPreference.objects.get_or_create(user=user)
                    )
                    preference.channels.filter(channel__in=channels).delete()
                    preference.channels.bulk_create(
                        [
                            preference.channels.model(
                                preference=preference, channel=code
                            )
                            for code in channels_form.cleaned_data["channels"]
                        ]
                    )
                    preference.channels_configured = True
                    preference.save(update_fields=["channels_configured"])
                    messages.success(request, "Настройки каналов сохранены.")
                    return redirect("notifications:preferences")
            elif action == "clear_channels":
                preference, _ = OrganizerNotificationPreference.objects.get_or_create(
                    user=user
                )
                preference.channels.all().delete()
                preference.channels_configured = True
                preference.save(update_fields=["channels_configured"])
                messages.success(request, "Уведомления по всем каналам отключены.")
                return redirect("notifications:preferences")
            else:
                raise PermissionDenied

        return render(
            request,
            "notifications/preferences.html",
            {
                "account_tab": "notifications",
                "channels": channels,
                "has_saved_channels": bool(preference and preference.channels.exists()),
                "channels_form": channels_form,
                "teams_form": teams_form,
                "show_teams": len(team_ids) > 1,
            },
        )
