from django.conf import settings


class EmailChannel:
    label = "Электронная почта"

    def configured(self):
        return bool(
            settings.SITE_URL and settings.MAILERS.get("default", {}).get("BACKEND")
        )

    def available(self, user):
        return bool(user.email_verified_at)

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
