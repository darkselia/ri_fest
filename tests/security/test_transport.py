import runpy

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse


@pytest.mark.django_db
def test_production_redirect_host_and_cookies(
    client, django_user_model, monkeypatch, settings
):
    monkeypatch.setenv("DJANGO_DEBUG", "False")
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "")
    monkeypatch.setenv("SITE_URL", "https://ri-fest.example.invalid")
    monkeypatch.setenv("DJANGO_TRUST_PROXY_HTTPS", "False")
    config = runpy.run_path(str(settings.BASE_DIR / "ri_fest" / "settings.py"))
    for name in (
        "DEBUG",
        "ALLOWED_HOSTS",
        "SECURE_SSL_REDIRECT",
        "SECURE_HSTS_SECONDS",
        "SECURE_PROXY_SSL_HEADER",
        "SESSION_COOKIE_SECURE",
        "CSRF_COOKIE_SECURE",
    ):
        setattr(settings, name, config[name])

    login = reverse("accounts:login")
    host = "ri-fest.example.invalid"
    redirect = client.get(login, HTTP_HOST=host)
    assert redirect.status_code == 301
    assert redirect.url == f"https://{host}{login}"
    assert (
        client.get(login, secure=True, HTTP_HOST="other.example.invalid").status_code
        == 400
    )

    response = client.get(login, secure=True, HTTP_HOST=host)
    assert response.status_code == 200
    assert response.headers["Strict-Transport-Security"] == "max-age=3600"
    assert response.cookies[settings.CSRF_COOKIE_NAME]["secure"]

    user = django_user_model.objects.create_user(
        "transport@example.invalid", "synthetic-transport-password"
    )
    response = client.post(
        login,
        {"username": user.email, "password": "synthetic-transport-password"},
        secure=True,
        HTTP_HOST=host,
    )
    assert response.url == reverse("accounts:home")
    assert response.cookies[settings.SESSION_COOKIE_NAME]["secure"]
    assert response.cookies[settings.SESSION_COOKIE_NAME]["httponly"]


@pytest.mark.parametrize(
    "site_url", ["", "http://site.example", "https://site.example:8443"]
)
def test_production_site_url_requires_https_origin(monkeypatch, settings, site_url):
    monkeypatch.setenv("DJANGO_DEBUG", "False")
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "site.example")
    monkeypatch.setenv("SITE_URL", site_url)
    with pytest.raises(ImproperlyConfigured, match="SITE_URL"):
        runpy.run_path(str(settings.BASE_DIR / "ri_fest" / "settings.py"))


@pytest.mark.parametrize(
    "site_url",
    [
        "http://localhost:0",
        "http://localhost:65536",
        "http://localhost:no-port",
        "http://localhost/account/",
        "http://localhost/?next=1",
    ],
)
def test_invalid_dev_site_url_fails_at_startup(monkeypatch, settings, site_url):
    monkeypatch.setenv("DJANGO_DEBUG", "True")
    monkeypatch.setenv("SITE_URL", site_url)
    with pytest.raises(ImproperlyConfigured, match="SITE_URL"):
        runpy.run_path(str(settings.BASE_DIR / "ri_fest" / "settings.py"))


@pytest.mark.parametrize(
    ("site_url", "canonical", "host"),
    [
        ("", "", None),
        (" http://LOCALHOST:8081/ ", "http://localhost:8081", "localhost"),
        ("http://[::1]:8081/", "http://[::1]:8081", "[::1]"),
    ],
)
def test_dev_site_url_is_optional_and_normalized(
    monkeypatch, settings, site_url, canonical, host
):
    monkeypatch.setenv("DJANGO_DEBUG", "True")
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "")
    monkeypatch.setenv("SITE_URL", site_url)
    config = runpy.run_path(str(settings.BASE_DIR / "ri_fest" / "settings.py"))
    assert config["SITE_URL"] == canonical
    assert config["ALLOWED_HOSTS"] == ([host] if host else [])


@pytest.mark.django_db
@pytest.mark.parametrize("trust_proxy", [False, True])
def test_registration_limit_uses_client_ip_only_behind_trusted_proxy(
    client, settings, trust_proxy
):
    settings.TRUST_PROXY_HTTPS = trust_proxy
    settings.AUTH_RATE_LIMITS = {"register": {"ip": (1, 60)}}
    url = reverse("accounts:register")
    assert client.post(url, HTTP_X_REAL_IP="192.0.2.1").status_code == 200
    response = client.post(url, HTTP_X_REAL_IP="192.0.2.2")
    assert response.status_code == (200 if trust_proxy else 429)
    assert client.post(url, HTTP_X_REAL_IP="192.0.2.1").status_code == 429
