import pytest
from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.deletion import ProtectedError
from django.test import RequestFactory
from django.urls import resolve, reverse

from content.admin import SiteLinkForm, SiteSettingsForm
from content.context_processors import site_settings
from content.models import ContentFile, Page, PageVersion, SiteLink, SiteSettings


@pytest.mark.django_db
def test_public_branding_without_festival_seed(client):
    site = SiteSettings.objects.get(pk=1)
    assert site.name == "Название сайта"
    assert site.title == "Добро пожаловать"
    assert site.logo_id is None
    home = client.get(reverse("home"))
    assert site.name in home.text
    assert site.title in home.text
    assert 'class="site-logo" src="/static/img/spark.svg"' in home.text
    for route in ("privacy_policy", "privacy_consent"):
        document = client.get(reverse(route))
        assert site.default_privacy_operator in document.text
        assert site.default_privacy_contact in document.text


@pytest.mark.django_db
def test_default_privacy_contact_is_prefilled_without_being_saved():
    site = SiteSettings.objects.get(pk=1)
    form = SiteSettingsForm(instance=site)
    default_contact = form["privacy_contact"].value()
    default_operator = form["privacy_operator"].value()
    assert default_operator == "организаторы сайта «Название сайта»"
    assert (
        default_contact
        == "По вопросам обработки персональных данных обращайтесь к организаторам сайта «Название сайта»."
    )

    data = {
        field: form[field].value() for field in ("name", "title", "settings_revision")
    }
    data["privacy_contact"] = default_contact
    data["privacy_operator"] = default_operator
    submitted = SiteSettingsForm(data, instance=site)
    assert submitted.is_valid(), submitted.errors
    saved = submitted.save()
    assert saved.privacy_contact == saved.privacy_operator == ""


@pytest.mark.django_db
def test_site_context_only_queries_for_public_page_and_page_preview(
    django_assert_num_queries,
):
    factory = RequestFactory()
    for name, count in (
        ("admin:content_page_add", 0),
        ("admin:festivals_schema_preview", 0),
        ("admin:content_page_preview", 2),
        ("home", 2),
    ):
        path = reverse(name)
        request = factory.get(path)
        request.resolver_match = resolve(path)
        with django_assert_num_queries(count):
            result = site_settings(request)
        assert bool(result) == bool(count)


@pytest.mark.django_db
def test_link_is_deleted_when_settings_are_saved(client, admin_user):
    site = SiteSettings.objects.get(pk=1)
    link = SiteLink.objects.create(
        settings=site, placement="header", title="Удалить", url="/x/"
    )
    client.force_login(admin_user)
    assert SiteLink.objects.filter(pk=link.pk).exists()
    footer = list(SiteLink.objects.filter(placement="footer"))
    data = {
        "name": "Сохранено",
        "title": "Титул сайта",
        "privacy_operator": "Тестовый оператор, тестовый адрес",
        "privacy_contact": "privacy@example.invalid",
        "settings_revision": client.get(
            reverse("admin:content_sitesettings_change", args=[1])
        )
        .context["adminform"]
        .form["settings_revision"]
        .value(),
        "_save": "1",
        "header_links-TOTAL_FORMS": "1",
        "header_links-INITIAL_FORMS": "1",
        "header_links-MIN_NUM_FORMS": "0",
        "header_links-MAX_NUM_FORMS": "1000",
        "header_links-0-id": str(link.pk),
        "header_links-0-DELETE": "on",
        "footer_links-TOTAL_FORMS": str(len(footer)),
        "footer_links-INITIAL_FORMS": str(len(footer)),
        "footer_links-MIN_NUM_FORMS": "0",
        "footer_links-MAX_NUM_FORMS": "1000",
    }
    for i, item in enumerate(footer):
        data.update(
            {
                f"footer_links-{i}-id": str(item.pk),
                f"footer_links-{i}-title": item.title,
                f"footer_links-{i}-url": item.url,
                f"footer_links-{i}-position": str(item.position),
                f"footer_links-{i}-visible": "on",
            }
        )
    response = client.post(reverse("admin:content_sitesettings_change", args=[1]), data)
    assert response.status_code == 302
    assert not SiteLink.objects.filter(pk=link.pk).exists()
    site.refresh_from_db()
    assert site.name == "Сохранено"
    assert site.title == "Титул сайта"
    assert site.privacy_operator == data["privacy_operator"]
    assert site.privacy_contact == data["privacy_contact"]
    for route in ("privacy_policy", "privacy_consent"):
        page = client.get(reverse(route))
        assert site.privacy_operator in page.text
        assert f'href="mailto:{site.privacy_contact}"' in page.text


@pytest.mark.django_db
def test_links_follow_publication_and_address(client):
    settings = SiteSettings.objects.get(pk=1)
    page = Page.objects.create(slug="draft-address", published_slug="old-address")
    version = PageVersion.objects.create(page=page, state="published", title="Страница")
    SiteLink.objects.create(
        settings=settings, placement="header", title="Меню страницы", page=page
    )
    html = client.get(reverse("home")).content.decode()
    assert 'href="/info/old-address/"' in html
    page.published_slug = "new-address"
    page.save()
    html = client.get(reverse("home")).content.decode()
    assert 'href="/info/new-address/"' in html and "/info/old-address/" not in html
    version.delete()
    assert "Меню страницы" not in client.get(reverse("home")).content.decode()


@pytest.mark.django_db
def test_navigation_external_links_and_restricted_page(client, django_user_model):
    site = SiteSettings.objects.get(pk=1)
    page = Page.objects.create(slug="members", published_slug="members")
    PageVersion.objects.create(
        page=page, state="published", title="Участникам", login_required=True
    )
    for placement in ("header", "footer"):
        SiteLink.objects.create(
            settings=site,
            placement=placement,
            title="Внешний сайт",
            url="https://example.invalid/",
        )
        SiteLink.objects.create(
            settings=site, placement=placement, title="Закрытая страница", page=page
        )
    response = client.get(reverse("home"))
    html = response.content.decode()
    assert html.count('<a href="https://example.invalid/">Внешний сайт</a>') == 3
    assert html.count('href="/info/members/"') == 3
    assert client.get(reverse("content_page", args=["members"])).url == (
        f"{reverse('accounts:login')}?next=/info/members/"
    )
    user = django_user_model.objects.create_user(
        "member-nav@example.invalid", "password"
    )
    client.force_login(user)
    assert client.get(reverse("content_page", args=["members"])).status_code == 200


@pytest.mark.django_db
def test_navigation_validation_and_order(client):
    for url in ("javascript:alert(1)", "//evil.example/", "/\\evil.example"):
        form = SiteLinkForm(data={"title": "Bad", "url": url, "position": 0})
        assert not form.is_valid()
    assert SiteLinkForm(
        data={"title": "Good", "url": "/info/example/", "position": 0}
    ).is_valid()
    settings = SiteSettings.objects.get(pk=1)
    SiteLink.objects.create(
        settings=settings,
        placement="header",
        title="Вторая ссылка",
        url="/two/",
        position=2,
    )
    SiteLink.objects.create(
        settings=settings,
        placement="header",
        title="Первая ссылка",
        url="/one/",
        position=1,
    )
    html = client.get(reverse("home")).content.decode()
    assert html.index("Первая ссылка") < html.index("Вторая ссылка")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "count,expected_sizes",
    [
        (0, []),
        (1, [1]),
        (5, [2, 2, 1]),
        (9, [3, 3, 3]),
        (16, [6, 5, 5]),
        (17, [6, 6, 5]),
    ],
)
def test_footer_links_are_balanced_and_keep_order(client, count, expected_sizes):
    site = SiteSettings.objects.get(pk=1)
    site.links.filter(placement="footer").delete()
    SiteLink.objects.bulk_create(
        [
            SiteLink(
                settings=site,
                placement="footer",
                title=f"Ссылка {i:02}",
                url=f"/item-{i}/",
                position=i,
            )
            for i in range(count)
        ]
    )
    response = client.get(reverse("home"))
    columns = response.context["site_footer_columns"]
    assert [len(column) for column in columns] == expected_sizes
    assert [link["title"] for column in columns for link in column] == [
        f"Ссылка {i:02}" for i in range(count)
    ]
    assert response.content.decode().count('class="site-footer__column"') == len(
        expected_sizes
    )


@pytest.mark.django_db
def test_site_image_is_only_current_asset(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    image = ContentFile.objects.create(
        name="a.png", original_name="a.png", file=SimpleUploadedFile("a.png", b"png")
    )
    document = ContentFile.objects.create(
        name="a.pdf", original_name="a.pdf", file=SimpleUploadedFile("a.pdf", b"pdf")
    )
    site = SiteSettings.objects.get(pk=1)
    assert client.get(reverse("site_image", args=["logo"])).status_code == 404
    site.logo = image
    site.save()
    with pytest.raises(ProtectedError):
        image.delete()
    response = client.get(reverse("site_image", args=["logo"]))
    assert (
        response.status_code == 200 and b"".join(response.streaming_content) == b"png"
    )
    assert client.post(reverse("site_image", args=["logo"])).status_code == 405
    assert client.get(reverse("site_image", args=["other"])).status_code == 404
    form = SiteSettingsForm(
        data={"name": "Тест", "title": "Титул", "logo": document.pk}
    )
    assert not form.is_valid()


@pytest.mark.django_db
def test_site_settings_requires_permission(client, admin_user, django_user_model):
    url = reverse("admin:content_sitesettings_change", args=[1])
    viewer = django_user_model.objects.create_user(
        "viewer@example.invalid", is_staff=True
    )
    client.force_login(viewer)
    assert client.get(url).status_code == 403
    client.force_login(admin_user)
    response = client.get(url)
    assert response.status_code == 200
    assert "header_links-TOTAL_FORMS" in response.content.decode()
    assert "footer_links-TOTAL_FORMS" in response.content.decode()


@pytest.mark.django_db
def test_organizer_can_access_site_settings(client, django_user_model):
    organizer = django_user_model.objects.create_user(
        "organizer-settings@example.invalid", is_staff=True
    )
    organizer.groups.add(Group.objects.get(name="Организаторы РИ-фест"))
    client.force_login(organizer)
    url = reverse("admin:content_sitesettings_change", args=[1])
    assert client.get(url).status_code == 200
    assert client.post(url, {}).status_code == 200


@pytest.mark.django_db
def test_site_name_is_used_on_login(client):
    site = SiteSettings.objects.get(pk=1)
    site.name = "Новое название"
    site.save()
    html = client.get(reverse("accounts:login")).content.decode()
    assert "Вход — Новое название" in html


@pytest.mark.django_db
def test_settings_editor_without_file_permission_cannot_select_files(
    client, django_user_model, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    image = ContentFile.objects.create(
        name="private.png",
        original_name="private.png",
        file=SimpleUploadedFile("private.png", b"png"),
    )
    page = Page.objects.create(slug="private-draft")
    PageVersion.objects.create(page=page, state="draft", title="Скрытый черновик")
    editor = django_user_model.objects.create_user(
        "editor@example.invalid", is_staff=True
    )
    site_group = Group.objects.get(name="Организаторы РИ-фест")
    site_group.permissions.remove(
        *Permission.objects.filter(
            content_type__app_label="content",
            content_type__model__in=["contentfile", "page"],
        )
    )
    editor.groups.add(site_group)
    editor.user_permissions.add(Permission.objects.get(codename="change_sitesettings"))
    client.force_login(editor)
    response = client.get(reverse("admin:content_sitesettings_change", args=[1]))
    assert response.status_code == 200
    assert "private.png" not in response.content.decode()
    assert "Скрытый черновик" not in response.content.decode()
    from tests.content.test_settings_revision import settings_payload

    data = settings_payload(client)
    index = int(data["header_links-TOTAL_FORMS"])
    data.update(
        {
            "name": "Разрешённое изменение",
            "title": "Титул сайта",
            "logo": image.pk,
            "header_links-TOTAL_FORMS": index + 1,
            f"header_links-{index}-title": "Ссылка",
            f"header_links-{index}-page": page.pk,
            f"header_links-{index}-url": "/allowed/",
            f"header_links-{index}-position": index,
        }
    )
    assert (
        client.post(
            reverse("admin:content_sitesettings_change", args=[1]), data
        ).status_code
        == 302
    )
    site = SiteSettings.objects.get(pk=1)
    assert site.name == "Разрешённое изменение" and site.logo_id is None
    assert not SiteLink.objects.filter(page=page).exists()


@pytest.mark.django_db
def test_settings_save_both_link_groups(client, admin_user):
    client.force_login(admin_user)
    page = Page.objects.create(slug="destination")
    existing = list(SiteLink.objects.filter(placement="footer"))
    data = {
        "name": "Новое имя",
        "title": "Титул сайта",
        "settings_revision": client.get(
            reverse("admin:content_sitesettings_change", args=[1])
        )
        .context["adminform"]
        .form["settings_revision"]
        .value(),
        "_save": "1",
        "header_links-TOTAL_FORMS": "1",
        "header_links-INITIAL_FORMS": "0",
        "header_links-MIN_NUM_FORMS": "0",
        "header_links-MAX_NUM_FORMS": "1000",
        "header_links-0-title": "Страница",
        "header_links-0-page": str(page.pk),
        "header_links-0-position": "0",
        "header_links-0-visible": "on",
        "footer_links-TOTAL_FORMS": str(len(existing)),
        "footer_links-INITIAL_FORMS": str(len(existing)),
        "footer_links-MIN_NUM_FORMS": "0",
        "footer_links-MAX_NUM_FORMS": "1000",
    }
    for i, link in enumerate(existing):
        data.update(
            {
                f"footer_links-{i}-id": str(link.pk),
                f"footer_links-{i}-title": link.title,
                f"footer_links-{i}-url": link.url,
                f"footer_links-{i}-position": str(link.position),
                f"footer_links-{i}-visible": "on",
            }
        )
    response = client.post(reverse("admin:content_sitesettings_change", args=[1]), data)
    assert response.status_code == 302
    assert SiteSettings.objects.get(pk=1).name == "Новое имя"
    assert SiteLink.objects.filter(placement="header", page=page).exists()
    assert SiteLink.objects.filter(placement="footer").count() == len(existing)
