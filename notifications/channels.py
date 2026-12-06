from django.conf import settings

# Adapters are added to this registry with their corresponding delivery tasks.
CHANNELS = {}


def available_channels(user):
    return {
        code: channel
        for code, channel in CHANNELS.items()
        if code in settings.NOTIFICATION_ENABLED_CHANNELS and channel.available(user)
    }


def selected_channels(user, preference=None):
    channels = available_channels(user)
    if preference is None or not preference.channels_configured:
        return {"email"} & channels.keys()
    return set(preference.channels.values_list("channel", flat=True)) & channels.keys()


def team_enabled(user, team_id, preference=None):
    from .access import notification_teams

    team_ids = set(notification_teams(user).values_list("pk", flat=True))
    if team_id not in team_ids:
        return False
    return (
        len(team_ids) == 1
        or preference is None
        or not preference.muted_teams.filter(pk=team_id).exists()
    )
