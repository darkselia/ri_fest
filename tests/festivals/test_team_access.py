from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from accounts.admin import organizer_permissions
from applications.models import Application
from applications.services import save_organizer_application
from billing.services import change_paid_amount
from content.models import Page, PageBlock, PageVersion
from festivals.access import managed_festivals, visible_festivals
from festivals.models import Festival, OrganizerTeam
from festivals.services import save_festival


@pytest.fixture
def teams(db, django_user_model):
    team_a = OrganizerTeam.objects.create(group=Group.objects.create(name="Команда А"))
    team_b = OrganizerTeam.objects.create(group=Group.objects.create(name="Команда Б"))
    test = OrganizerTeam.objects.get(is_test=True)
    for team in (team_a, team_b, test):
        team.group.permissions.set(organizer_permissions(team))
    organizer = django_user_model.objects.create_user(
        "team-a@example.invalid", is_staff=True
    )
    organizer.groups.add(team_a.group)
    tester = django_user_model.objects.create_user(
        "team-test@example.invalid", is_staff=True
    )
    tester.groups.add(test.group)
    participant = django_user_model.objects.create_user("participant@example.invalid")
    now = timezone.now()
    start = timezone.localdate() + timedelta(days=30)
    festivals = [
        Festival.objects.create(
            team=team,
            name=name,
            status="open",
            published_at=now,
            start_date=start,
            end_date=start + timedelta(days=2),
        )
        for team, name in ((team_a, "A"), (team_b, "B"), (test, "Тест"))
    ]
    return organizer, tester, participant, team_a, team_b, test, festivals


@pytest.mark.django_db
def test_team_lists_and_public_visibility(teams):
    organizer, tester, participant, team_a, team_b, test, festivals = teams
    assert set(managed_festivals(organizer)) == {festivals[0]}
    assert set(visible_festivals(participant)) == set(festivals[:2])
    assert set(visible_festivals(tester)) == set(festivals)
    organizer.groups.add(team_b.group)
    assert set(managed_festivals(organizer)) == set(festivals[:2])
    test.group.delete()
    festivals[2].refresh_from_db()
    assert festivals[2].team_id is None
    assert festivals[2] not in visible_festivals(tester)


@pytest.mark.django_db
def test_test_card_and_application_are_hidden_after_removal(client, teams):
    _, tester, _, _, _, test, festivals = teams
    page = Page.objects.create(slug="team-card", published_slug="team-card")
    version = PageVersion.objects.create(page=page, state="published", title="Страница")
    PageBlock.objects.create(
        version=version, position=0, kind="festival", festival=festivals[2]
    )
    application = Application.objects.create(
        owner=tester, festival=festivals[2], status="active"
    )
    url = reverse("content_page", args=[page.slug])
    assert "Тест" not in client.get(url).content.decode()
    client.force_login(tester)
    assert "Тест" in client.get(url).content.decode()
    assert (
        client.get(reverse("applications:detail", args=[application.pk])).status_code
        == 200
    )
    tester.groups.remove(test.group)
    assert "Тест" not in client.get(url).content.decode()
    assert (
        client.get(reverse("applications:detail", args=[application.pk])).status_code
        == 404
    )
    assert Application.objects.filter(pk=application.pk).exists()


@pytest.mark.django_db
def test_cross_team_payment_and_admin_are_rejected(client, teams):
    organizer, _, participant, _, _, _, festivals = teams
    application = Application.objects.create(
        owner=participant, festival=festivals[1], status="active"
    )
    client.force_login(organizer)
    response = client.get(
        reverse("admin:festivals_festival_change", args=[festivals[1].pk])
    )
    assert response.status_code in (302, 403, 404)
    response = client.get(
        reverse("admin:applications_application_answers"), {"festival": festivals[1].pk}
    )
    assert response.status_code == 404
    with pytest.raises(PermissionDenied):
        change_paid_amount(
            festival_id=festivals[1].pk,
            application_id=application.pk,
            actor=organizer,
            action="add",
            amount=Decimal("100"),
            operation_id=uuid4(),
        )
    application.refresh_from_db()
    assert application.paid_amount == 0


@pytest.mark.django_db
def test_organizer_cannot_register_nonmember_for_test_festival(teams):
    _, tester, participant, _, _, _, festivals = teams
    with pytest.raises(PermissionDenied):
        save_organizer_application(
            actor=tester,
            festival_id=festivals[2].pk,
            owner_id=participant.pk,
            data={},
        )
    assert not Application.objects.filter(
        owner=participant, festival=festivals[2]
    ).exists()


@pytest.mark.django_db
def test_festival_creation_and_transfer_require_team_authority(teams, admin_user):
    organizer, _, _, team_a, team_b, _, festivals = teams
    created = save_festival(
        None, actor=organizer, changes={"name": "Новый", "team_id": team_a.pk}
    )
    assert created.team_id == team_a.pk
    with pytest.raises(PermissionDenied):
        save_festival(
            None, actor=organizer, changes={"name": "Чужой", "team_id": team_b.pk}
        )
    with pytest.raises(PermissionDenied):
        save_festival(created.pk, actor=organizer, changes={"team_id": team_b.pk})
    save_festival(created.pk, actor=admin_user, changes={"team_id": team_b.pk})
    created.refresh_from_db()
    assert created.team_id == team_b.pk
    assert created not in managed_festivals(organizer)


@pytest.mark.django_db
def test_personal_filter_only_affects_superuser_lists(
    client, teams, admin_user, django_user_model
):
    _, _, _, team_a, _, _, festivals = teams
    other_admin = django_user_model.objects.create_superuser(
        "another-admin@example.invalid", "password"
    )
    client.force_login(admin_user)
    response = client.post(
        reverse("admin_team_preference"), {"hidden_teams": [team_a.pk]}
    )
    assert response.status_code == 302
    listing = client.get(
        reverse("admin:festivals_festival_changelist")
    ).content.decode()
    assert ">A<" not in listing
    assert (
        client.get(
            reverse("admin:festivals_festival_change", args=[festivals[0].pk])
        ).status_code
        == 200
    )
    assert festivals[0] in visible_festivals(admin_user)
    client.force_login(other_admin)
    assert (
        ">A<"
        in client.get(reverse("admin:festivals_festival_changelist")).content.decode()
    )


@pytest.mark.django_db
def test_team_membership_enables_staff_and_site_remains_restricted(
    client, teams, django_user_model
):
    _, _, _, team_a, _, _, _ = teams
    user = django_user_model.objects.create_user("new-organizer@example.invalid")
    user.groups.add(team_a.group)
    user.refresh_from_db()
    assert user.is_staff
    client.force_login(user)
    assert client.get(reverse("admin:content_page_changelist")).status_code == 403
    assert (
        client.get(reverse("admin:content_sitesettings_change", args=[1])).status_code
        == 403
    )


@pytest.mark.django_db
def test_superuser_transfers_archived_festival_without_changing_application(
    client, teams, admin_user
):
    _, _, participant, team_a, team_b, _, festivals = teams
    festival = festivals[0]
    festival.status = "archived"
    festival.save(update_fields=["status"])
    application = Application.objects.create(
        owner=participant, festival=festival, status="archived", paid_amount=100
    )
    client.force_login(admin_user)
    url = reverse("admin:festivals_festival_transfer_team", args=[festival.pk])
    assert client.get(url).status_code == 200
    assert client.post(url, {"team": team_b.pk}).status_code == 302
    festival.refresh_from_db()
    application.refresh_from_db()
    assert festival.team_id == team_b.pk
    assert application.festival_id == festival.pk and application.paid_amount == 100


@pytest.mark.django_db
def test_group_admin_creates_team_and_grants_organizer_permissions(
    client, admin_user, django_user_model
):
    client.force_login(admin_user)
    add_url = reverse("admin:auth_group_add")
    defaults = client.get(add_url).context["adminform"].form["permissions"].value()
    response = client.post(add_url, {"name": "Новая команда", "permissions": defaults})
    assert response.status_code == 302
    team = OrganizerTeam.objects.get(group__name="Новая команда")
    user = django_user_model.objects.create_user("new-team@example.invalid")
    user.groups.add(team.group)
    user.refresh_from_db()
    assert user.is_staff and user.has_perm("festivals.add_festival")
    assert user.has_perm("applications.change_application")
    assert not user.has_perm("content.change_page")

    url = reverse("admin:auth_group_change", args=[team.group_id])
    view_permission = team.group.permissions.get(codename="view_application")
    response = client.post(
        url, {"name": team.group.name, "permissions": [view_permission.pk]}
    )
    assert response.status_code == 302
    user = django_user_model.objects.get(pk=user.pk)
    assert user.has_perm("applications.view_application")
    assert not user.has_perm("applications.change_application")
    assert not user.has_perm("festivals.add_festival")


@pytest.mark.django_db
@pytest.mark.parametrize("grant_via_group", [True, False])
def test_admin_access_with_only_site_permissions(
    client, admin_user, django_user_model, grant_via_group
):
    client.force_login(admin_user)
    permission_ids = list(
        Permission.objects.filter(
            content_type__app_label="content",
            codename__in=("change_page", "view_contentfile", "change_sitesettings"),
        ).values_list("pk", flat=True)
    )
    response = client.post(
        reverse("admin:auth_group_add"),
        {
            "name": "Редакторы сайта",
            "permissions": permission_ids if grant_via_group else [],
        },
    )
    assert response.status_code == 302
    group = Group.objects.get(name="Редакторы сайта")
    assert set(group.permissions.values_list("pk", flat=True)) == (
        set(permission_ids) if grant_via_group else set()
    )
    editor = django_user_model.objects.create_user("site-only@example.invalid")
    editor.groups.add(group)
    if not grant_via_group:
        editor.user_permissions.set(permission_ids)
    editor.refresh_from_db()
    client.force_login(editor)

    file_list = reverse("admin:content_contentfile_changelist")
    settings_url = reverse("admin:content_sitesettings_change", args=[1])
    page_list = reverse("admin:content_page_changelist")
    applications = reverse("admin:applications_application_changelist")
    response = client.get(page_list)
    assert response.status_code == 200
    assert file_list in response.content.decode()
    assert settings_url in response.content.decode()
    assert applications not in response.content.decode()
    assert client.get(file_list).status_code == 200
    assert client.get(settings_url).status_code == 200
    assert client.get(reverse("admin:content_page_add")).status_code == 403
    assert client.get(applications).status_code == 403
