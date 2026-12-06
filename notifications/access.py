from festivals.models import OrganizerTeam


def notification_teams(user):
    if not user.is_authenticated or not user.is_active or not user.is_staff:
        return OrganizerTeam.objects.none()
    return (
        OrganizerTeam.objects.filter(group__in=user.groups.all())
        .select_related("group")
        .order_by("group__name", "pk")
    )


def can_manage_notifications(user):
    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and (user.is_superuser or notification_teams(user).exists())
    )
