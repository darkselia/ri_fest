from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.models import VKIdentity

from .access import can_manage_notifications, notification_teams
from .channels import available_channels, configured_channels
from .models import NotificationEvent, NotificationSubscription, PersonalEvent
from .vk import profile_name


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def preferences(request):
    users = get_user_model().objects.filter(pk=request.user.pk)
    error = ""
    if request.method == "POST":
        wants_json = request.headers.get("Accept") == "application/json"
        with transaction.atomic():
            user = users.select_for_update().first()
            teams, channels, allowed, selected, snapshot = _matrix(user)
            try:
                previous = signing.loads(
                    request.POST.get("snapshot", ""), salt="notifications.matrix"
                )
            except signing.BadSignature:
                previous = None
            posted = set(request.POST.getlist("subscriptions"))
            scope_matches = isinstance(previous, dict) and all(
                previous.get(key) == snapshot[key]
                for key in ("user", "teams", "channels", "vk_identity")
            )
            if not scope_matches or not posted <= allowed:
                error = "Состав групп или каналов изменился. Проверьте показанные настройки и повторите выбор."
            elif (
                previous.get("selected") != snapshot["selected"]
                and posted != selected.keys()
            ):
                error = "Настройки уже изменились. Здесь показаны сохранённые значения. Проверьте их и повторите выбор."
            else:
                _save_selection(user, selected, posted)
                if wants_json:
                    _, _, _, _, snapshot = _matrix(user)
                    return JsonResponse(
                        {
                            "snapshot": signing.dumps(
                                snapshot, salt="notifications.matrix"
                            )
                        }
                    )
        if error and wants_json:
            return JsonResponse({"error": error}, status=409)
        if not error:
            messages.success(request, "Настройки уведомлений сохранены.")
            return redirect("notifications:preferences")
    else:
        user = users.first()
        teams, channels, _, selected, snapshot = _matrix(user)
    tables = []
    for scope, team, choices in [
        ("personal", None, PersonalEvent.choices),
        *((str(team.pk), team, NotificationEvent.Type.choices) for team in teams),
    ]:
        rows = []
        for event_type, label in choices:
            cells = [
                {
                    "value": f"{scope}:{event_type}:{code}",
                    "label": item.label,
                    "checked": f"{scope}:{event_type}:{code}" in selected,
                }
                for code, item in channels.items()
            ]
            rows.append({"label": label, "cells": cells})
        tables.append(
            {
                "team": team,
                "title": str(team) if team else "О моём участии",
                "rows": rows,
            }
        )
    vk_binding = VKIdentity.objects.filter(user=user).first()
    return render(
        request,
        "notifications/preferences.html",
        {
            "account_tab": "notifications",
            "channels": channels,
            "tables": tables,
            "snapshot": signing.dumps(snapshot, salt="notifications.matrix"),
            "error": error,
            "has_selection": bool(selected),
            "email_unverified": "email" in configured_channels()
            and not user.email_verified_at,
            "email_address": user.email,
            "vk_configured": bool(settings.VK_GROUP_ID and settings.VK_COMMUNITY_TOKEN),
            "vk_binding": vk_binding,
            "vk_profile_name": profile_name(vk_binding.vk_user_id)
            if vk_binding
            else "",
        },
        status=409 if error else 200,
    )


def _matrix(user):
    if user is None or not user.is_active:
        raise PermissionDenied
    teams = list(notification_teams(user)) if can_manage_notifications(user) else []
    channels = available_channels(user)
    team_ids = sorted(team.pk for team in teams)
    allowed = {
        f"{scope}:{event_type}:{channel}"
        for scope, choices in [
            ("personal", PersonalEvent.choices),
            *((str(team.pk), NotificationEvent.Type.choices) for team in teams),
        ]
        for event_type, _ in choices
        for channel in channels
    }
    selected = {}
    for pk, team_id, event_type, channel in NotificationSubscription.objects.filter(
        Q(team_id__in=team_ids)
        | Q(team__isnull=True, event_type__in=PersonalEvent.values),
        user=user,
        channel__in=channels,
    ).values_list("pk", "team_id", "event_type", "channel"):
        value = (
            f"{team_id if team_id is not None else 'personal'}:{event_type}:{channel}"
        )
        if value in allowed:
            selected[value] = pk
    snapshot = {
        "user": user.pk,
        "teams": team_ids,
        "channels": sorted(channels),
        "selected": sorted(selected),
        "vk_identity": VKIdentity.objects.filter(user=user)
        .values_list("pk", flat=True)
        .first(),
    }
    return teams, channels, allowed, selected, snapshot


def _save_selection(user, selected, posted):
    removed = selected.keys() - posted
    if removed:
        NotificationSubscription.objects.filter(
            user=user, pk__in=[selected[value] for value in removed]
        ).delete()
    NotificationSubscription.objects.bulk_create(
        [
            NotificationSubscription(
                user=user,
                team_id=None if team_id == "personal" else int(team_id),
                event_type=event_type,
                channel=channel,
            )
            for team_id, event_type, channel in (
                value.split(":", 2) for value in posted - selected.keys()
            )
        ]
    )
