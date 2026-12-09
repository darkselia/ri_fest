from festivals.access import selectable_teams


def notification_teams(user):
    return selectable_teams(user).order_by("group__name", "pk")


def can_manage_notifications(user):
    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and (user.is_superuser or notification_teams(user).exists())
    )
