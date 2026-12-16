from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import close_old_connections, connection
from django.test import Client
from django.urls import reverse

from content.models import SiteLink, SiteSettings
from tests.content.test_settings_revision import link_prefix, settings_payload

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        connection.vendor != "postgresql", reason="Requires isolated PostgreSQL"
    ),
]


def test_parallel_settings_posts_save_one_whole_aggregate(admin_user):
    first, second = Client(), Client()
    first.force_login(admin_user)
    second.force_login(admin_user)
    site, _ = SiteSettings.objects.get_or_create(pk=1)
    link = SiteLink.objects.create(
        settings=site, placement="footer", title="Исходная", url="/test/"
    )
    data = settings_payload(first)
    prefix = link_prefix(data, link)
    barrier = Barrier(2)

    def save(pair):
        client, name = pair
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            response = client.post(
                reverse("admin:content_sitesettings_change", args=[1]),
                {
                    **data,
                    "name": name,
                    f"{prefix}-title": name,
                },
            )
            return response.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(save, [(first, "Первая"), (second, "Вторая")]))
    assert sorted(statuses) == [200, 302]
    site.refresh_from_db()
    link.refresh_from_db()
    assert site.name == link.title
    assert site.name in ("Первая", "Вторая")
