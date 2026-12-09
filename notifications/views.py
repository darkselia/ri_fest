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
from .channels import available_channels, configured_channels
from .models import NotificationEvent, NotificationSubscription


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def preferences(request):
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if not can_manage_notifications(user):
            raise PermissionDenied
        teams = list(notification_teams(user))
        channels = available_channels(user)
        snapshot = {
            "teams": sorted(team.pk for team in teams),
            "channels": sorted(channels),
        }
        token = signing.dumps(snapshot, salt="notifications.matrix")
        allowed = {
            f"{team.pk}:{event_type}:{channel}"
            for team in teams
            for event_type, _ in NotificationEvent.Type.choices
            for channel in channels
        }
        selected = {
            f"{team_id}:{event_type}:{channel}"
            for team_id, event_type, channel in NotificationSubscription.objects.filter(
                user=user
            ).values_list("team_id", "event_type", "channel")
        }
        error = ""
        if request.method == "POST":
            try:
                previous = signing.loads(
                    request.POST.get("snapshot", ""), salt="notifications.matrix"
                )
            except signing.BadSignature:
                previous = None
            posted = set(request.POST.getlist("subscriptions"))
            if previous != snapshot or not posted <= allowed:
                error = "Состав групп или каналов изменился. Обновите страницу и проверьте настройки."
            else:
                NotificationSubscription.objects.filter(
                    user=user, team_id__in=snapshot["teams"], channel__in=channels
                ).delete()
                NotificationSubscription.objects.bulk_create(
                    [
                        NotificationSubscription(
                            user=user,
                            team_id=int(team_id),
                            event_type=event_type,
                            channel=channel,
                        )
                        for team_id, event_type, channel in (
                            value.split(":", 2) for value in posted
                        )
                    ]
                )
                messages.success(request, "Настройки уведомлений сохранены.")
                return redirect("notifications:preferences")
        tables = []
        for team in teams:
            rows = []
            for event_type, label in NotificationEvent.Type.choices:
                cells = [
                    {
                        "value": f"{team.pk}:{event_type}:{code}",
                        "label": item.label,
                        "checked": f"{team.pk}:{event_type}:{code}" in selected,
                    }
                    for code, item in channels.items()
                ]
                rows.append({"label": label, "cells": cells})
            tables.append({"team": team, "rows": rows})
        return render(
            request,
            "notifications/preferences.html",
            {
                "account_tab": "notifications",
                "channels": channels,
                "tables": tables,
                "snapshot": token,
                "error": error,
                "has_selection": bool(selected & allowed),
                "email_unverified": "email" in configured_channels()
                and not user.email_verified_at,
                "email_address": user.email,
            },
            status=409 if error else 200,
        )
