from urllib.parse import unquote, urlencode

import pytest
from django.urls import reverse

from applications.models import Application
from tests.applications.test_submission import payload

pytestmark = pytest.mark.django_db


def with_return(url, target):
    return f"{url}?{urlencode({'return_to': target})}"


def test_return_preserves_list_filter_and_save(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    origin = reverse("accounts:home") + "?tab=drafts&page=2"
    listing = client.get(origin)
    assert f"return_to={origin}" in unquote(listing.text.replace("&amp;", "&"))
    url = with_return(reverse("applications:new"), origin)
    assert client.get(url).context["back_url"] == origin
    data = payload(client, festival, field, price, option, "draft")
    response = client.post(url, data)
    assert response.status_code == 302
    assert client.get(response.url).context["back_url"] == origin


def test_return_from_festival_and_withdrawal(client, cabinet):
    owner, _, festival, *_ = cabinet
    client.force_login(owner)
    url = with_return(reverse("applications:new"), "/info/rules/?source=poster")
    assert client.get(url).context["back_url"] == "/info/rules/?source=poster"
    application = Application.objects.create(
        owner=owner, festival=festival, status="active"
    )
    edit = with_return(
        reverse("applications:edit", args=[application.pk]), "/account/?tab=submitted"
    )
    withdraw = with_return(
        reverse("applications:withdraw", args=[application.pk]), edit
    )
    response = client.get(withdraw)
    assert response.context["back_url"] == edit
    response = client.post(withdraw, {"confirmation": "invalid"})
    assert response.status_code == 409 and response.context["back_url"] == edit


def test_same_site_referrer_survives_save_without_query(client, cabinet):
    owner, _, festival, field, price, option = cabinet
    client.force_login(owner)
    url = reverse("applications:new")
    origin = "/info/rules/?source=link"
    response = client.get(url, HTTP_REFERER="http://testserver" + origin)
    assert response.context["back_url"] == origin
    data = payload(client, festival, field, price, option, "draft")
    data["return_to"] = origin
    saved = client.post(url, data)
    assert saved.status_code == 302
    assert client.get(saved.url).context["back_url"] == origin


@pytest.mark.parametrize(
    "target",
    [
        "https://outside.invalid/",
        "//outside.invalid/",
        "/accounts/logout/",
        "/missing/",
    ],
)
def test_invalid_or_external_return_uses_list(client, cabinet, target):
    owner, *_ = cabinet
    client.force_login(owner)
    response = client.get(with_return(reverse("applications:new"), target))
    assert response.context["back_url"] == reverse("accounts:home")


def test_direct_entry_uses_list_and_withdrawal_uses_application(client, cabinet):
    owner, _, festival, *_ = cabinet
    client.force_login(owner)
    assert client.get(reverse("applications:new")).context["back_url"] == reverse(
        "accounts:home"
    )
    application = Application.objects.create(
        owner=owner, festival=festival, status="active"
    )
    response = client.get(reverse("applications:withdraw", args=[application.pk]))
    assert response.context["back_url"] == reverse(
        "applications:detail", args=[application.pk]
    )
