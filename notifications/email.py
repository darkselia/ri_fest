from applications.models import Application
from content.email import email_message

from .models import NotificationEvent, PersonalEvent
from .presentation import describe_application_event, describe_personal_event


def build_email(deliveries, *, dispatch_id=None):
    first = deliveries[0]
    event = first.event
    if event.event_type in PersonalEvent.values:
        title, details, festival, url, _ = describe_personal_event(event)
        return email_message(
            f"{title} · {festival}",
            f"{title}\nФестиваль: {festival}\n{details}\n\nОткрыть анкету: {url}",
            first.recipient.email,
            title=title,
            subtitle=festival,
            url=url,
            button="Открыть анкету",
            template="emails/participant_notification.html",
            data={"details": details},
            headers={"Message-ID": f"<notification-{dispatch_id}@ri-fest.local>"}
            if dispatch_id is not None
            else None,
        )
    app = event.application
    event_type = event.event_type
    types = NotificationEvent.Type
    notice = describe_application_event(deliveries)
    actors = ", ".join(
        dict.fromkeys(
            item.event.actor.get_full_name().strip() or item.event.actor.email
            for item in deliveries
            if item.event.actor_id and item.event.actor_id != app.owner_id
        )
    )
    action = (
        "Изменения анкеты"
        if event_type == types.UPDATED
        else event.get_event_type_display()
    )
    lines = [
        "Здравствуйте!",
        "",
        notice.subtitle,
        "",
        f"Фестиваль: {notice.festival}",
        f"Шаблон анкеты: {notice.template}",
        f"Аккаунт участника: {notice.participant}",
    ]
    if actors:
        lines.append(f"Организатор: {actors}")
    if event_type in (types.FIRST_SUBMISSION, types.REPEATED_SUBMISSION):
        lines.append(f"Email: {notice.participant_email}")
    if event_type == types.UPDATED:
        lines.append(f"Изменено: {notice.changed_fields}")
    else:
        lines.append(f"Статус при событии: {notice.status.label}")
    lines.extend(
        [f"Дата события: {notice.event_date}", "", f"Открыть анкету: {notice.url}"]
    )
    return email_message(
        f"{notice.festival}: {action}",
        "\n".join(lines),
        first.recipient.email,
        title=notice.title,
        subtitle=notice.subtitle,
        url=notice.url,
        button="Открыть анкету",
        template=f"emails/{event_type}.html",
        data={
            "festival": notice.festival,
            "application_template": notice.template,
            "participant": notice.participant,
            "participant_email": notice.participant_email,
            "organizer_name": actors,
            "actor_unknown": event.actor_id is None,
            "status": notice.status.label,
            "active": notice.status == Application.Status.ACTIVE,
            "event_date": notice.event_date,
            "changed_fields": notice.changed_fields,
        },
        notification_type=event.get_event_type_display(),
        headers={"Message-ID": f"<notification-{dispatch_id}@ri-fest.local>"}
        if dispatch_id is not None
        else None,
    )
