import json
import re
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import uuid4

import pytest
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts.services import (
    change_email,
    send_email_change_confirmation,
    send_verification_email,
)
from content.models import ContentFile, SiteSettings


@pytest.mark.parametrize(
    "replacement", ["--color-accent-renamed:", "--color-accent: var(--other);"]
)
def test_email_colors_report_invalid_required_token(settings, tmp_path, replacement):
    from content.email import email_colors

    source = (settings.BASE_DIR / "static/shared/theme.css").read_text(encoding="utf-8")
    changed, count = re.subn(
        r"--color-accent:\s*#[0-9a-fA-F]+\s*;", replacement, source, count=1
    )
    assert count == 1
    path = tmp_path / "static/shared/theme.css"
    path.parent.mkdir(parents=True)
    path.write_text(changed, encoding="utf-8")
    settings.BASE_DIR = tmp_path
    with pytest.raises(ValueError, match="--color-accent"):
        email_colors()


def test_email_colors_read_current_theme(settings):
    from content.email import email_colors

    css = (settings.BASE_DIR / "static/shared/theme.css").read_text(encoding="utf-8")
    assert f"--color-accent: {email_colors()['accent']};" in css


@pytest.mark.parametrize(
    "replacement",
    [
        "/* --color-accent: #c52117; */ --color-accent: var(--other);",
        "--color-accent: #c52117; --color-accent: #112233;",
        "--color-accent: #12345678;",
    ],
)
def test_email_colors_reject_ambiguous_or_unsupported_tokens(
    settings, tmp_path, replacement
):
    from content.email import email_colors

    source = (settings.BASE_DIR / "static/shared/theme.css").read_text(encoding="utf-8")
    changed, count = re.subn(
        r"--color-accent:\s*#[0-9a-fA-F]+\s*;", replacement, source, count=1
    )
    assert count == 1
    path = tmp_path / "static/shared/theme.css"
    path.parent.mkdir(parents=True)
    path.write_text(changed, encoding="utf-8")
    settings.BASE_DIR = tmp_path
    with pytest.raises(ValueError, match="--color-accent"):
        email_colors()


def test_email_template_color_tokens_are_provided(settings):
    from content.email import email_colors

    templates = settings.BASE_DIR / "templates"
    used = {
        name
        for folder in templates.rglob("emails")
        if folder.is_dir()
        for path in folder.rglob("*.html")
        for name in re.findall(
            r"\bcolors\.([a-zA-Z0-9_]+)", path.read_text(encoding="utf-8")
        )
    }
    assert used
    assert used <= email_colors().keys()


@pytest.mark.django_db
def test_email_renders_html_and_plain_text_with_shared_colors():
    from content.email import email_colors, email_message

    url = "https://example.invalid/confirm"
    message = email_message(
        "Подтверждение",
        f"Откройте {url}",
        "member@example.invalid",
        title="Подтверждение",
        url=url,
        button="Подтвердить",
        template="accounts/emails/verification.html",
    )
    html, content_type = message.alternatives[0]
    assert content_type == "text/html"
    assert url in message.body and url in html
    assert email_colors()["accent"] in html
    assert email_colors()["background"] in html
    assert "{{" not in html


@pytest.mark.django_db
@pytest.mark.postgres
def test_account_email_design_uses_site_settings(settings, django_user_model, client):
    settings.SITE_URL = "http://localhost:8081"
    alias = "account-alias.example.invalid"
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, alias]
    settings.MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {"host": "mailpit", "port": 1025, "timeout": 5},
        }
    }
    logo = ContentFile.objects.create(
        name="Логотип", original_name="logo.png", file="test/logo.png"
    )
    SiteSettings.objects.update_or_create(
        pk=1, defaults={"name": "Тестовый фестиваль", "logo": logo}
    )
    address = f"email-design-{uuid4().hex}@example.invalid"
    user = django_user_model.objects.create_user(address, "password")
    request = RequestFactory().get("/", HTTP_HOST=alias)
    assert send_verification_email(user, request)
    user.email_verified_at = timezone.now()
    user.save(update_fields=["email_verified_at"])
    response = client.post(
        reverse("accounts:password_reset"), {"email": address}, HTTP_HOST=alias
    )
    assert response.url == reverse("accounts:password_reset_done")
    settings.EMAIL_VERIFICATION_REQUIRED = True
    new_address = address.replace("email-design-", "email-design-change-")
    pending_user, status = change_email(user.pk, new_address, "password")
    assert status == "pending"
    assert send_email_change_confirmation(pending_user, request)
    messages = []
    for recipient in (address, new_address):
        with urlopen(
            "http://mailpit:8025/api/v1/search?"
            + urlencode({"query": f"to:{recipient}"}),
            timeout=5,
        ) as response:
            messages.extend(json.load(response)["messages"])
    expected = {
        "Подтверждение email": ("Подтвердите электронную почту", "/accounts/activate/"),
        "Подтверждение нового email": (
            "Подтвердите новый email",
            reverse("accounts:email_change_confirm", args=["token"]).split("token")[0],
        ),
        "Восстановление пароля": ("Восстановите пароль", "/accounts/reset/"),
    }
    assert len(messages) == len(expected)
    for item in messages:
        with urlopen(
            f"http://mailpit:8025/api/v1/message/{item['ID']}", timeout=5
        ) as response:
            message = json.load(response)
        title, path = expected[item["Subject"].split(" — ")[0]]
        assert title in message["HTML"]
        assert "Тестовый фестиваль" in message["HTML"]
        assert "Личный кабинет" in message["HTML"]
        assert "http://localhost:8081/site-image/logo/" in message["HTML"]
        assert settings.SITE_URL + path in message["Text"]
        assert settings.SITE_URL + path in message["HTML"]
