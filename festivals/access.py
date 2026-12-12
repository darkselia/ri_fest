from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models import Q

from .models import Festival, OrganizerTeam


def managed_festivals(user, queryset=None, *, apply_preference=False):
    if queryset is None:
        queryset = Festival.objects.all()
    if not user.is_authenticated or not user.is_active or not user.is_staff:
        return queryset.none()
    if user.is_superuser:
        if apply_preference:
            return queryset.exclude(team__in=user.hidden_teams.all())
        return queryset
    return queryset.filter(team__group__in=user.groups.all())


def visible_festivals(user, queryset=None):
    if queryset is None:
        queryset = Festival.objects.all()
    if user.is_authenticated and user.is_active and user.is_superuser:
        return queryset
    allowed = Q(team__isnull=False, team__is_test=False)
    if user.is_authenticated and user.is_active:
        allowed |= Q(team__is_test=True, team__group__in=user.groups.all())
    return queryset.filter(allowed)


def require_management(user, festival):
    users = get_user_model().objects.filter(pk=user.pk, is_active=True)
    if connection.in_atomic_block:
        users = users.select_for_update()
    user = users.first()
    if user is None:
        raise PermissionDenied
    _check_management(user, festival)


def require_management_locked(user, festival):
    """The caller must hold a row lock on this freshly loaded user."""
    if not connection.in_atomic_block:
        raise RuntimeError("A locked user requires an active transaction.")
    _check_management(user, festival)


def _check_management(user, festival):
    if not managed_festivals(user).filter(pk=festival.pk).exists():
        raise PermissionDenied


def require_visibility(user, festival):
    if not visible_festivals(user).filter(pk=festival.pk).exists():
        raise PermissionDenied


def selectable_teams(user):
    if not user.is_authenticated or not user.is_active or not user.is_staff:
        return OrganizerTeam.objects.none()
    if user.is_superuser:
        return OrganizerTeam.objects.select_related("group")
    return OrganizerTeam.objects.filter(group__in=user.groups.all()).select_related(
        "group"
    )
