import pytest
from django.urls import reverse

from content.models import ContentFile, SiteLink, SiteSettings

pytestmark = pytest.mark.django_db


def settings_payload(client):
    response = client.get(reverse("admin:content_sitesettings_change", args=[1]))
    form = response.context["adminform"].form
    data = {"name": form["name"].value(), "_save": "1"}
    for name in (
        "title",
        "privacy_operator",
        "privacy_contact",
        "logo",
        "favicon",
        "settings_revision",
    ):
        if name in form.fields:
            data[name] = form[name].value() or ""
    for inline in response.context["inline_admin_formsets"]:
        formset = inline.formset
        data.update(
            {field.html_name: field.value() for field in formset.management_form}
        )
        for link_form in formset.initial_forms:
            for field in link_form:
                if field.name == "visible":
                    if field.value():
                        data[field.html_name] = "on"
                else:
                    data[field.html_name] = (
                        "" if field.value() is None else field.value()
                    )
    return data


def test_old_settings_tab_cannot_overwrite_name(client, admin_user):
    client.force_login(admin_user)
    old = settings_payload(client)
    url = reverse("admin:content_sitesettings_change", args=[1])
    assert client.post(url, {**old, "name": "Новое название"}).status_code == 302
    response = client.post(url, {**old, "name": "Старые настройки"})
    assert SiteSettings.objects.get(pk=1).name == "Новое название"
    assert response.status_code == 200
    assert response.context["adminform"].form.errors


def link_prefix(data, link):
    return next(
        key[:-3]
        for key, value in data.items()
        if key.endswith("-id") and str(value) == str(link.pk)
    )


@pytest.mark.parametrize(
    "change", ["header", "footer", "reorder", "delete", "logo", "favicon"]
)
def test_conflict_in_any_part_prevents_partial_save(client, admin_user, change):
    client.force_login(admin_user)
    site = SiteSettings.objects.get(pk=1)
    header = SiteLink.objects.create(
        settings=site, placement="header", title="Шапка", url="/header/", position=2
    )
    footer = SiteLink.objects.create(
        settings=site, placement="footer", title="Футер", url="/footer/", position=2
    )
    old = settings_payload(client)
    newer = dict(old)
    header_prefix, footer_prefix = link_prefix(old, header), link_prefix(old, footer)
    if change in ("header", "footer"):
        newer[f"{header_prefix if change == 'header' else footer_prefix}-title"] = (
            "Свежая ссылка"
        )
    elif change == "reorder":
        newer[f"{header_prefix}-position"] = "9"
    elif change == "delete":
        newer[f"{footer_prefix}-DELETE"] = "on"
    else:
        image = ContentFile.objects.create(
            name="image.png", original_name="image.png", file="unused-test-image.png"
        )
        newer[change] = str(image.pk)
    url = reverse("admin:content_sitesettings_change", args=[1])
    assert client.post(url, newer).status_code == 302
    expected_settings = SiteSettings.objects.values().get(pk=1)
    expected_links = list(SiteLink.objects.order_by("pk").values())
    stale = {
        **old,
        "name": "Не сохранять",
        f"{header_prefix}-title": "Старый ввод",
        f"{footer_prefix}-DELETE": "on",
    }
    response = client.post(url, stale)
    assert response.status_code == 200
    assert "Настройки сайта или ссылки изменились" in response.text
    assert SiteSettings.objects.values().get(pk=1) == expected_settings
    assert list(SiteLink.objects.order_by("pk").values()) == expected_links
    assert response.context["adminform"].form["name"].value() == "Не сохранять"
    assert (
        response.context["adminform"].form["settings_revision"].value()
        == old["settings_revision"]
    )


@pytest.mark.parametrize("revision", [None, "", "invalid"])
def test_settings_revision_cannot_be_omitted_or_forged(client, admin_user, revision):
    client.force_login(admin_user)
    data = settings_payload(client)
    before = SiteSettings.objects.values().get(pk=1)
    if revision is None:
        data.pop("settings_revision")
    else:
        data["settings_revision"] = revision
    data["name"] = "Не сохранять"
    response = client.post(reverse("admin:content_sitesettings_change", args=[1]), data)
    assert response.status_code == 200
    assert "Настройки сайта или ссылки изменились" in response.text
    assert SiteSettings.objects.values().get(pk=1) == before


def test_invalid_settings_keep_revision_and_allow_retry(client, admin_user):
    client.force_login(admin_user)
    data = settings_payload(client)
    url = reverse("admin:content_sitesettings_change", args=[1])
    response = client.post(url, {**data, "name": ""})
    assert response.status_code == 200
    assert (
        response.context["adminform"].form["settings_revision"].value()
        == data["settings_revision"]
    )
    assert client.post(url, {**data, "name": "Исправлено"}).status_code == 302
    assert SiteSettings.objects.get(pk=1).name == "Исправлено"
