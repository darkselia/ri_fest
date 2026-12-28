import pytest
from django.urls import reverse


@pytest.mark.django_db
def test_organizer_guide_requires_staff(client, django_user_model):
    guide = reverse("guide")
    organizers = reverse("organizer_guide")
    user = django_user_model.objects.create_user(email="guide@example.invalid")

    for account in (None, user):
        if account:
            client.force_login(account)
        assert organizers not in client.get(guide).text
        assert client.get(organizers).status_code == 302

    user.is_staff = True
    user.save(update_fields=["is_staff"])
    assert organizers in client.get(guide).text
    response = client.get(organizers)
    assert response.status_code == 200
    assert "Как сверить платежи" in response.text
