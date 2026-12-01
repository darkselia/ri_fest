from django.contrib.auth import get_user_model
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from festivals.models import OrganizerTeam


@receiver(m2m_changed, sender=get_user_model().groups.through)
def synchronize_team_membership(
    sender, instance, action, reverse, model, pk_set, using, **kwargs
):
    User = get_user_model()
    if reverse:
        user_ids = (
            set(pk_set)
            if pk_set is not None
            else set(instance.user_set.using(using).values_list("pk", flat=True))
        )
    else:
        user_ids = {instance.pk}
    if action in {"pre_add", "pre_remove", "pre_clear"}:
        list(
            User.objects.using(using)
            .select_for_update()
            .filter(pk__in=user_ids)
            .order_by("pk")
        )
    if action == "post_add":
        if reverse:
            is_team = (
                OrganizerTeam.objects.using(using).filter(group_id=instance.pk).exists()
            )
            if is_team:
                User.objects.using(using).filter(pk__in=user_ids).update(is_staff=True)
        elif OrganizerTeam.objects.using(using).filter(group_id__in=pk_set).exists():
            User.objects.using(using).filter(pk=instance.pk).update(is_staff=True)
