import re
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse

from .models import SiteSettings


def site_email_context(url=""):
    site = SiteSettings.objects.filter(pk=1).first()
    base = settings.SITE_URL
    if not base and url:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
    logo = (
        base + reverse("site_image", args=["logo"])
        if site and site.logo_id and base
        else ""
    )
    icon = (
        base + reverse("site_image", args=["favicon"])
        if site and site.favicon_id and base
        else logo
    )
    return {
        "site_name": site.name if site else "РИ-фест",
        "logo_url": logo,
        "icon_url": icon,
        "account_url": base + reverse("accounts:home") if base else "",
        "preferences_url": base + reverse("notifications:preferences") if base else "",
        "colors": email_colors(),
        "row_icons": {
            name: base + staticfiles_storage.url(f"img/email/{name}.png")
            for name in ("calendar", "person", "mail", "tag", "clock")
        }
        if base
        else {},
    }


def email_colors():
    css = (Path(settings.BASE_DIR) / "static/shared/theme.css").read_text(
        encoding="utf-8"
    )
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    light_themes = re.findall(r"(?<![\w.#:-])html:root\s*\{([^{}]*)\}", css)
    if len(light_themes) != 1:
        raise ValueError(
            "Для писем требуется один блок html:root в static/shared/theme.css."
        )
    light_theme = light_themes[0]
    names = (
        "accent",
        "secondary",
        "text",
        "white",
        "background",
        "surface",
        "festival-background",
        "base-200",
        "base-700",
        "header-background",
        "success-bg",
        "success-text",
    )
    colors = {}
    for name in names:
        values = re.findall(
            rf"(?<![\w-])--color-{re.escape(name)}\s*:\s*([^;{{}}]+)\s*;",
            light_theme,
        )
        if len(values) != 1 or not re.fullmatch(
            r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})", values[0].strip()
        ):
            raise ValueError(
                f"Для писем требуется одно значение --color-{name} в формате #RGB или #RRGGBB в светлой теме static/shared/theme.css."
            )
        colors[name.replace("-", "_")] = values[0].strip()
    return colors


def email_message(
    subject,
    body,
    recipient,
    *,
    title,
    subtitle="",
    url="",
    button="",
    headers=None,
    template,
    data=None,
    notification_type="",
):
    context = site_email_context(url)
    context.update(
        {
            "title": title,
            "subtitle": subtitle,
            "url": url,
            "button": button,
            "notification_type": notification_type,
        }
    )
    context.update(data or {})
    message = EmailMultiAlternatives(
        subject, body, settings.DEFAULT_FROM_EMAIL, [recipient], headers=headers
    )
    message.attach_alternative(render_to_string(template, context), "text/html")
    return message
