import pytest
from django.contrib.auth.models import Group, Permission

from festivals.access import managed_festivals
from festivals.models import Festival, OrganizerTeam


@pytest.mark.django_db
def test_removed_team_loses_access_without_removing_other_roles(member, superuser):
    groups = [
        Group.objects.create(name=name)
        for name in ("Тестовая команда А", "Тестовая команда Б")
    ]
    teams = [OrganizerTeam.objects.create(group=group) for group in groups]
    festivals = [
        Festival.objects.create(name=f"Фестиваль {i}", team=team)
        for i, team in enumerate(teams)
    ]
    permission = Permission.objects.get(
        content_type__app_label="auth", codename="view_group"
    )
    member.user_permissions.add(permission)
    member.groups.add(*groups)
    member.refresh_from_db()
    assert member.is_staff and set(managed_festivals(member)) == set(festivals)
    member.groups.remove(groups[0])
    member.refresh_from_db()
    assert member.is_staff and list(managed_festivals(member)) == [festivals[1]]
    assert member.has_perm("auth.view_group")
    assert set(managed_festivals(superuser)) >= set(festivals)
