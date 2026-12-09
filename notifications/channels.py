from urllib.parse import urlsplit

from django.conf import settings


class EmailChannel:
    label = "Электронная почта"

    def configured(self):
        try:
            url = urlsplit(settings.SITE_URL)
            return bool(
                url.scheme in ("http", "https")
                and url.hostname
                and url.port != 0
                and not url.username
                and not url.password
                and not url.path
                and not url.query
                and not url.fragment
                and settings.MAILERS.get("default", {}).get("BACKEND")
            )
        except ValueError:
            return False

    def available(self, user):
        return bool(user.email_verified_at)

    def send(self, delivery):
        from .email import send_email_delivery

        return send_email_delivery(delivery.pk)

    def send_dispatch(self, dispatch, deliveries):
        from .email import build_email

        return build_email(deliveries, dispatch_id=dispatch.pk).send()


CHANNELS = {"email": EmailChannel()}


def configured_channels():
    return {code: channel for code, channel in CHANNELS.items() if channel.configured()}


def available_channels(user):
    return {
        code: channel
        for code, channel in configured_channels().items()
        if channel.available(user)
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
