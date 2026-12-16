import os

import pytest
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.urls import reverse


@pytest.mark.django_db
def test_home_renders_public_placeholder(client):
    response = client.get(reverse("home"))

    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("text/html")
    assert {"pages/home.html", "layouts/site.html"} <= {
        template.name for template in response.templates
    }
    assert '<html lang="ru">' in response.text


@pytest.mark.django_db
def test_home_connects_discoverable_stylesheet_and_original_brand(client):
    response = client.get(reverse("home"))

    assert 'href="/static/site/site.css"' in response.text
    assert finders.find("site/site.css") is not None
    assert 'src="/static/brand/ri-fest-2027-avatar.webp"' in response.text
    assert finders.find(os.path.normpath("brand/ri-fest-2027-avatar.webp")) is not None


@pytest.mark.parametrize(
    "name",
    [
        "ri-fest-2027-lodging.xlsx",
        "ri-fest-2027-avatar.png",
        "ri-fest-2027-avatar_smoll.png",
        "ri-fest-2027-cover.png",
    ],
)
def test_seed_sources_are_not_public_static_files(name):
    assert finders.find(f"brand/{name}") is None


def test_static_rebuild_removes_legacy_sources_and_preserves_uploads(
    settings, tmp_path
):
    settings.STATIC_ROOT = tmp_path / "static"
    settings.MEDIA_ROOT = tmp_path / "media"
    legacy = settings.STATIC_ROOT / "brand" / "ri-fest-2027-lodging.xlsx"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"synthetic legacy file")
    upload = settings.MEDIA_ROOT / "example.txt"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"synthetic upload")

    call_command("collectstatic", clear=True, interactive=False, verbosity=0)

    assert not legacy.exists()
    assert sorted(path.name for path in legacy.parent.iterdir()) == [
        "ri-fest-2027-avatar.webp"
    ]
    assert upload.read_bytes() == b"synthetic upload"
