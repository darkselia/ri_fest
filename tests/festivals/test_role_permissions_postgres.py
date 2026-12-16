import pytest
from django.contrib.auth.models import Group

from accounts.admin import organizer_permissions
from festivals.models import OrganizerTeam

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def expected_permissions(is_site):
    # The default policy recorded in festivals migration 0010.
    expected = {
        f"festivals.{action}_festival"
        for action in ("add", "view", "change", "delete", "publish", "restore")
    }
    expected.update(
        f"applications.{action}_application" for action in ("add", "view", "change")
    )
    for model in ("formfield", "formoption", "serviceoption"):
        expected.update(
            f"applications.{action}_{model}"
            for action in ("add", "view", "change", "delete")
        )
    if is_site:
        for model in ("page", "contentfile"):
            expected.update(
                f"content.{action}_{model}"
                for action in ("add", "view", "change", "delete")
            )
        expected.update({"content.view_sitesettings", "content.change_sitesettings"})
    return expected


@pytest.mark.parametrize("is_site", [False, True])
def test_restored_team_has_exact_default_permissions(is_site):
    team = OrganizerTeam.objects.get(
        **({"is_site": True} if is_site else {"is_test": True})
    )
    actual = {
        f"{app}.{codename}"
        for app, codename in team.group.permissions.values_list(
            "content_type__app_label", "codename"
        )
    }
    assert actual == expected_permissions(is_site)


@pytest.mark.parametrize("role", ["ordinary", "site", "staff", "superuser"])
def test_default_user_roles_do_not_gain_implicit_permissions(django_user_model, role):
    user = django_user_model.objects.create_user(
        f"role-{role}@example.invalid", is_staff=True, is_superuser=role == "superuser"
    )
    if role == "ordinary":
        group = Group.objects.create(name="Обычная команда проверки прав")
        team = OrganizerTeam.objects.create(group=group)
        group.permissions.set(organizer_permissions(team))
        user.groups.add(group)
    elif role == "site":
        user.groups.add(OrganizerTeam.objects.get(is_site=True).group)

    if role == "superuser":
        assert user.has_perm("applications.delete_application")
        assert user.has_perm("content.change_page")
    else:
        assert user.get_all_permissions() == (
            set() if role == "staff" else expected_permissions(role == "site")
        )
