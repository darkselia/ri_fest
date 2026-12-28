from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import User
from applications.date_fees import get_current_fee
from applications.models import (
    Application,
    ApplicationAnswer,
    ApplicationNumberSequence,
    ApplicationServiceSelection,
    FeePeriod,
    FormField,
    FormOption,
    ServiceOption,
)
from billing.calculator import calc_application_total, calendar_cutoff, make_snapshot
from billing.models import AuditEvent, FeeLock
from content.models import PageBlock
from festivals.models import Festival, OrganizerTeam


def validate_demo_links(festival):
    checks = (
        ApplicationAnswer.objects.filter(application__festival=festival).exclude(
            field__festival=festival
        ),
        ApplicationServiceSelection.objects.filter(
            application__festival=festival
        ).exclude(option__field__festival=festival),
        FeeLock.objects.filter(application__festival=festival).exclude(
            field__festival=festival
        ),
    )
    if any(query.exists() for query in checks):
        raise CommandError(
            "Демо-данные содержат связи с другим фестивалем; изменения отменены."
        )


PEOPLE = [
    ("Алексей", "Смирнов"),
    ("Мария", "Иванова"),
    ("Дмитрий", "Кузнецов"),
    ("Анна", "Попова"),
    ("Илья", "Соколов"),
    ("Екатерина", "Лебедева"),
    ("Максим", "Козлов"),
    ("Полина", "Новикова"),
    ("Артём", "Морозов"),
    ("Ольга", "Волкова"),
    ("Никита", "Зайцев"),
    ("Софья", "Павлова"),
    ("Егор", "Семёнов"),
    ("Вера", "Голубева"),
    ("Кирилл", "Виноградов"),
    ("Лена", "Беляева"),
    ("Роман", "Комаров"),
    ("Дарья", "Орлова"),
]

ABOUT = [
    "Играю несколько лет, люблю камерные сюжеты и знакомиться с людьми. Могу помочь с реквизитом.",
    "Буду впервые. Пока присматриваюсь к программе, но на настолки и мастерскую точно загляну.",
    "Еду с подругой на машине. Если кому-то по пути из города, есть одно свободное место.",
    "Вожу игры и иногда пишу сценарии. Могу провести короткую игру вечером, если будет запрос.",
    "Хочется сменить обстановку, погулять и провести выходные без телефона. Особых пожеланий нет.",
    "Участвовал(а) в прошлом году — понравилась дружелюбная атмосфера. В этот раз приеду пораньше.",
    "Люблю мастерить: могу привезти материалы и показать, как делать простые кожаные брелоки.",
    "Пока не знаю, на сколько получится приехать из-за работы. Уточню даты ближе к событию.",
]


class Command(BaseCommand):
    help = "Заменить фестивали и анкеты реалистичными демонстрационными данными."

    def add_arguments(self, parser):
        parser.add_argument(
            "--mode",
            choices=("reset", "add", "refresh"),
            default="refresh",
            help="reset: очистить тестовые фестивали (только DEBUG); add: добавить; refresh: обновить сидированные.",
        )
        parser.add_argument(
            "--apply", action="store_true", help="Выполнить выбранный режим."
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Только показать план."
        )

    def handle(self, *args, **options):
        mode = options["mode"]
        if mode == "reset" and not settings.DEBUG:
            raise CommandError("Режим reset разрешён только при DEBUG=True.")
        team = (
            OrganizerTeam.objects.filter(is_test=True).select_related("group").first()
        )
        if team is None:
            raise CommandError("Не найдена тестовая команда организаторов.")
        targets = Festival.objects.filter(team=team)
        if mode == "refresh":
            targets = targets.filter(is_demo_seed=True)
        if mode == "add":
            targets = targets.none()
        emails = [
            f"demo-participant-{index:02d}@example.invalid"
            for index in range(1, len(PEOPLE) + 1)
        ]
        collisions = list(
            User.objects.filter(email__in=emails)
            .exclude(groups=team.group)
            .values_list("email", flat=True)
        )
        today = timezone.localdate()
        specs = [
            (
                "Тест: фестиваль в процессе",
                "running",
                today - timedelta(days=1),
                today + timedelta(days=2),
            ),
            (
                "Северный ветер",
                "open",
                today + timedelta(days=60),
                today + timedelta(days=63),
            ),
            (
                "Мастерская миров",
                "draft",
                today + timedelta(days=90),
                today + timedelta(days=92),
            ),
            (
                "Осенние встречи",
                "archived",
                today - timedelta(days=23),
                today - timedelta(days=20),
            ),
            (
                "Игры у озера",
                "open",
                today + timedelta(days=35),
                today + timedelta(days=37),
            ),
        ]
        if not options["apply"] or options["dry_run"]:
            self.stdout.write(
                f"Режим {mode}: "
                + {
                    "reset": "удалить тестовые фестивали и связанные данные; аккаунты сохраняются",
                    "add": "добавить демо-пользователей и данные без удаления текущих",
                    "refresh": "заменить сидированные тестовые фестивали и связанные данные; аккаунты сохраняются",
                }[mode]
                + ". Для выполнения добавьте --apply."
            )
            if mode in ("reset", "refresh"):
                festivals = list(targets.order_by("pk").values_list("pk", "name"))
                self.stdout.write(
                    f"Найдено фестивалей: {len(festivals)}, их анкет: "
                    f"{Application.objects.filter(festival_id__in=[pk for pk, _ in festivals]).count()}."
                )
                for pk, name in festivals:
                    self.stdout.write(f"  {pk}: {name}")
                ids = [pk for pk, _ in festivals]
                apps = Application.objects.filter(festival_id__in=ids)
                fields = FormField.objects.filter(festival_id__in=ids)
                related = (
                    ("Поля анкеты", fields),
                    ("Ответы", ApplicationAnswer.objects.filter(application__in=apps)),
                    (
                        "Выборы услуг",
                        ApplicationServiceSelection.objects.filter(
                            application__in=apps
                        ),
                    ),
                    ("Тарифные периоды", FeePeriod.objects.filter(field__in=fields)),
                    ("Варианты ответа", FormOption.objects.filter(field__in=fields)),
                    ("Варианты услуг", ServiceOption.objects.filter(field__in=fields)),
                    (
                        "Фиксации оплаты",
                        FeeLock.objects.filter(
                            Q(application__in=apps) | Q(field__in=fields)
                        ),
                    ),
                    (
                        "История платежей",
                        AuditEvent.objects.filter(application__in=apps),
                    ),
                    (
                        "Счётчики анкет",
                        ApplicationNumberSequence.objects.filter(festival_id__in=ids),
                    ),
                    (
                        "Блоки страниц, у которых будет убрана ссылка на фестиваль",
                        PageBlock.objects.filter(festival_id__in=ids),
                    ),
                    ("Анкеты", apps),
                )
                for label, queryset in related:
                    object_ids = list(
                        queryset.order_by("pk").values_list("pk", flat=True)
                    )
                    self.stdout.write(f"  {label}: {len(object_ids)}, ID: {object_ids}")
            self.stdout.write(
                f"Планируется создать 4 тестовых фестиваля и использовать {len(emails)} демо-аккаунтов."
            )
            for name, status, start, end in specs:
                self.stdout.write(
                    f"  Новый фестиваль: {name}, {status}, {start} — {end}"
                )
            existing_users = {
                user.email: user for user in User.objects.filter(email__in=emails)
            }
            for email in emails:
                user = existing_users.get(email)
                if user is None:
                    action = "создать без пароля"
                elif email in collisions:
                    action = "конфликт"
                elif not user.is_staff:
                    action = f"использовать ID {user.pk}, включить доступ сотрудника"
                else:
                    action = f"использовать ID {user.pk}"
                self.stdout.write(f"  {email}: {action}")
            for email in collisions:
                self.stdout.write(
                    f"  Конфликтующий аккаунт вне тестовой команды: {email}"
                )
            return

        with transaction.atomic():
            team = OrganizerTeam.objects.select_for_update().get(
                pk=team.pk, is_test=True
            )
            festival_ids = []
            if mode in ("reset", "refresh"):
                festival_ids = list(
                    targets.select_for_update()
                    .order_by("pk")
                    .values_list("pk", flat=True)
                )
            list(
                User.objects.select_for_update().filter(email__in=emails).order_by("pk")
            )
            if (
                User.objects.filter(email__in=emails)
                .exclude(groups=team.group)
                .exists()
            ):
                raise CommandError(
                    "Демо-адрес занят пользователем вне тестовой группы."
                )
            if festival_ids:
                Application.objects.filter(festival_id__in=festival_ids).delete()
                FormField.objects.filter(festival_id__in=festival_ids).delete()
                Festival.objects.filter(pk__in=festival_ids).delete()

            participants = []
            for index, (first, last) in enumerate(PEOPLE, 1):
                email = f"demo-participant-{index:02d}@example.invalid"
                user, created = User.objects.get_or_create(
                    email=email,
                    defaults={
                        "first_name": first,
                        "last_name": last,
                        "is_active": True,
                        "is_staff": True,
                    },
                )
                if created:
                    user.set_unusable_password()
                    user.save()
                    user.groups.add(team.group)
                else:
                    if not user.groups.filter(pk=team.group_id).exists():
                        raise CommandError(
                            "Демо-адрес занят пользователем вне тестовой группы."
                        )
                    if not user.is_staff:
                        user.is_staff = True
                        user.save(update_fields=["is_staff"])
                participants.append(user)

            # Each account has one main application. The first six have two
            # more and the next six have one more across the demo festivals.
            owners_by_festival = (
                participants[6:10],
                participants + participants[:3],
                [],
                participants[3:6] + participants[10:12],
                participants[:6],
            )
            for fi, (name, status, start, end) in enumerate(specs):
                festival = Festival.objects.create(
                    team=team,
                    is_demo_seed=True,
                    name=name,
                    status=status,
                    start_date=start,
                    end_date=end,
                    published_at=None if status == "draft" else timezone.now(),
                )
                participant_template = festival.application_templates.create(
                    name="Заявка участника"
                )
                fields = {}

                def field(key, kind, label, **kwargs):
                    fields[key] = FormField.objects.create(
                        festival=festival,
                        template=participant_template,
                        field_type=kind,
                        label=label,
                        order=len(fields),
                        **kwargs,
                    )
                    return fields[key]

                if fi == 0:
                    field(
                        "welcome",
                        "info",
                        "Добро пожаловать на тестовый фестиваль",
                        help_text="Пример информационного блока для проверки анкеты.",
                    )
                    field(
                        "name",
                        "text",
                        "Имя или игровой псевдоним",
                        is_required=True,
                        in_application_name=True,
                    )
                    field("about", "textarea", "Что вам интересно на фестивале?")
                    field("age", "number", "Возраст", is_required=True)
                    field("guests", "number", "Сколько сопровождающих приедет?")
                    field("arrival", "day", "Когда планируете приехать?")
                    field("volunteer", "boolean", "Можете помочь на площадке?")
                    field(
                        "rules",
                        "boolean",
                        "Я ознакомился(-ась) с правилами",
                        is_required=True,
                    )
                    field(
                        "organizer_note",
                        "text",
                        "Заметка организатора",
                        is_active=False,
                    )
                    choice = field("transport", "single", "Как доберётесь?")
                    choice_options = [
                        FormOption.objects.create(field=choice, label=x, order=i)
                        for i, x in enumerate(
                            ["Автобус из города", "На своей машине", "Пока не решил(а)"]
                        )
                    ]
                    multi = field("interests", "multi", "Что хотите попробовать?")
                    multi_options = [
                        FormOption.objects.create(field=multi, label=x, order=i)
                        for i, x in enumerate(
                            [
                                "Ролевые игры",
                                "Мастерские",
                                "Настольные игры",
                                "Провести свою активность",
                            ]
                        )
                    ]
                    lodging = field(
                        "lodging", "service1", "Проживание — 2 070 ₽ за ночь"
                    )
                    stay = [
                        ServiceOption.objects.create(
                            field=lodging,
                            label=f"Ночь {start + timedelta(days=i):%d.%m}",
                            service_date=start + timedelta(days=i),
                            price=Decimal("2070.00"),
                            order=i,
                        )
                        for i in range(3)
                    ]
                    meals = field("meals", "service", "Питание")
                    meal_options = [
                        ServiceOption.objects.create(
                            field=meals,
                            label=label,
                            service_date=start + timedelta(days=day),
                            price=Decimal(price),
                            order=i,
                        )
                        for i, (day, label, price) in enumerate(
                            [
                                (1, "Пятница, обед", "450"),
                                (1, "Пятница, ужин", "400"),
                                (2, "Суббота, завтрак", "250"),
                                (2, "Суббота, обед", "450"),
                                (2, "Суббота, ужин", "400"),
                            ]
                        )
                    ]
                    meal_options.append(
                        ServiceOption.objects.create(
                            field=meals,
                            label="Питаюсь самостоятельно",
                            is_opt_out=True,
                            order=5,
                        )
                    )
                    fee = field("fee", "datefee", "Организационный взнос")
                    for ends_on, amount in [
                        (today + timedelta(days=1), "1300.00"),
                        (today + timedelta(days=2), "1400.00"),
                        (None, "1800.00"),
                    ]:
                        FeePeriod.objects.create(
                            field=fee, ends_on=ends_on, amount=Decimal(amount)
                        )
                elif fi == 1:
                    field(
                        "name",
                        "text",
                        "Как к вам обращаться?",
                        is_required=True,
                        in_application_name=True,
                    )
                    field("about", "textarea", "Расскажите, с каким настроением едете")
                    field("arrival", "day", "День приезда")
                    field("camp", "boolean", "Планирую жить в палатке")
                    field(
                        "rules",
                        "boolean",
                        "Согласен(-на) с правилами лагеря",
                        is_required=True,
                    )
                    field(
                        "organizer_note",
                        "text",
                        "Заметка организатора",
                        is_active=False,
                    )
                    choice = field("role", "single", "Что вам ближе?")
                    choice_options = [
                        FormOption.objects.create(field=choice, label=x, order=i)
                        for i, x in enumerate(["Игрок", "Мастер", "Помощник"])
                    ]
                    multi = field("food", "multi", "Какие активности интересны?")
                    multi_options = [
                        FormOption.objects.create(field=multi, label=x, order=i)
                        for i, x in enumerate(
                            [
                                "Полевые игры",
                                "Поход к озеру",
                                "Костёр и песни",
                                "Обмен настольными играми",
                            ]
                        )
                    ]
                    lodging = field("lodging", "service1", "Место в гостевом доме")
                    stay = [
                        ServiceOption.objects.create(
                            field=lodging,
                            label="Ночь в общей комнате",
                            price=Decimal("1800"),
                        ),
                        ServiceOption.objects.create(
                            field=lodging,
                            label="Без проживания",
                            is_opt_out=True,
                            order=1,
                        ),
                    ]
                    meals = field("meals", "service", "Общие ужины")
                    meal_options = [
                        ServiceOption.objects.create(
                            field=meals, label=x, price=Decimal("350"), order=i
                        )
                        for i, x in enumerate(["Ужин в пятницу", "Ужин в субботу"])
                    ]
                    meal_options.append(
                        ServiceOption.objects.create(
                            field=meals,
                            label="Не участвовать в общих ужинах",
                            is_opt_out=True,
                            order=2,
                        )
                    )
                    fee = field("fee", "datefee", "Взнос участника")
                    for ends_on, amount in [
                        (today + timedelta(days=30), "900.00"),
                        (None, "1100.00"),
                    ]:
                        FeePeriod.objects.create(
                            field=fee, ends_on=ends_on, amount=Decimal(amount)
                        )
                elif fi in (2, 4):
                    field(
                        "name",
                        "text",
                        "Имя для бейджа",
                        is_required=True,
                        in_application_name=True,
                    )
                    field("about", "textarea", "Чему хотите научиться?")
                    field("age", "number", "Возраст")
                    multi = field("craft", "multi", "Какие мастерские выбрать?")
                    multi_options = [
                        FormOption.objects.create(field=multi, label=x, order=i)
                        for i, x in enumerate(
                            [
                                "Рисование карты",
                                "Основы вёрстки буклета",
                                "Создание персонажа",
                                "Командная игра по вечерам",
                            ]
                        )
                    ]
                    choice_options = []
                    stay = meal_options = []
                else:
                    field(
                        "name",
                        "text",
                        "Имя участника",
                        is_required=True,
                        in_application_name=True,
                    )
                    field("about", "textarea", "Что запомнилось больше всего?")
                    multi = field("return", "multi", "Что повторить в следующий раз?")
                    multi_options = [
                        FormOption.objects.create(field=multi, label=x, order=i)
                        for i, x in enumerate(
                            ["Игры", "Мастерские", "Общий ужин", "Прогулка"]
                        )
                    ]
                    choice_options = []
                    stay = meal_options = []
                    fee = field("fee", "datefee", "Взнос участника")
                    FeePeriod.objects.create(
                        field=fee, ends_on=None, amount=Decimal("700.00")
                    )
                for pi, owner in enumerate(owners_by_festival[fi]):
                    app_status = (
                        "archived"
                        if status == "archived"
                        else (
                            "draft"
                            if fi == 1 and pi == 0
                            else "withdrawn"
                            if fi == 1 and pi in (2, 9, 15, 17)
                            else "active"
                        )
                    )
                    app = Application.objects.create(
                        owner=owner,
                        festival=festival,
                        template=participant_template,
                        status=app_status,
                    )
                    display_name = f"{owner.first_name} {owner.last_name}"
                    if fi == 1 and pi >= len(participants):
                        display_name = ("Лисёнок", "Вереск", "Сокол")[
                            pi - len(participants)
                        ]
                    if app_status == "draft":
                        ApplicationAnswer.objects.create(
                            application=app, field=fields["name"], value=display_name
                        )
                        continue
                    answers = {
                        "name": display_name,
                        "about": ABOUT[(pi + 3 * fi) % len(ABOUT)],
                        "rules": True,
                    }
                    if "age" in fields:
                        answers["age"] = 19 + (pi * 7) % 43
                    if "guests" in fields and pi % 4:
                        answers["guests"] = pi % 3
                    if "arrival" in fields and pi % 5:
                        answers["arrival"] = (
                            start + timedelta(days=pi % 3)
                        ).isoformat()
                    if "volunteer" in fields:
                        answers["volunteer"] = pi % 4 == 0
                    if "camp" in fields:
                        answers["camp"] = pi % 3 == 0
                    if "transport" in fields or "role" in fields:
                        key = "transport" if "transport" in fields else "role"
                        if pi % 6 != 5:
                            answers[key] = str(
                                choice_options[pi % len(choice_options)].pk
                            )
                    multi_key = (
                        "interests"
                        if "interests" in fields
                        else "food"
                        if "food" in fields
                        else "craft"
                        if "craft" in fields
                        else "return"
                    )
                    if pi % 7:
                        answers[multi_key] = (
                            [str(o.pk) for o in multi_options]
                            if pi % 5 == 0
                            else [
                                str(o.pk)
                                for o in multi_options[: pi % len(multi_options)]
                            ]
                            if pi % 4
                            else []
                        )
                    if pi % 6 == 4:
                        answers.pop("about", None)
                    if "organizer_note" in fields:
                        answers["organizer_note"] = (
                            "Уточнить время приезда"
                            if pi % 2
                            else "Постоянный участник"
                        )
                    answers = {
                        key: value for key, value in answers.items() if key in fields
                    }
                    ApplicationAnswer.objects.bulk_create(
                        [
                            ApplicationAnswer(application=app, field=fields[k], value=v)
                            for k, v in answers.items()
                        ]
                    )
                    selected = []
                    if stay:
                        selected.append(stay[0] if pi % 4 != 3 else stay[-1])
                    if meal_options:
                        selected.extend(
                            [meal_options[-1]]
                            if pi % 5 == 3
                            else [
                                meal_options[j]
                                for j in range(len(meal_options) - 1)
                                if (j + pi) % 3 == 0
                            ]
                        )
                    ApplicationServiceSelection.objects.bulk_create(
                        [
                            ApplicationServiceSelection(application=app, option=o)
                            for o in selected
                        ]
                    )
                    if pi % 3 == 0 and "fee" in fields:
                        at = (
                            calendar_cutoff(festival)
                            if status == "archived"
                            else timezone.now()
                        )
                        FeeLock.objects.create(
                            application=app,
                            field=fields["fee"],
                            amount=get_current_fee(fields["fee"], at=at),
                            locked_at=at,
                        )
                    total = calc_application_total(app)["total"]
                    app.paid_amount = (
                        Decimal("0")
                        if pi % 4 == 0
                        else total / 2
                        if pi % 4 == 1
                        else total
                        if pi % 4 == 2
                        else total + Decimal("500")
                    ).quantize(Decimal("0.01"))
                    app.was_submitted = app_status != "draft"
                    if status == "archived":
                        app.financial_snapshot = make_snapshot(
                            app, at=calendar_cutoff(festival)
                        )
                        app.financial_snapshot_current = True
                    app.save(
                        update_fields=(
                            "paid_amount",
                            "was_submitted",
                            "financial_snapshot",
                            "financial_snapshot_current",
                        )
                    )
                if fi == 1:
                    event_template = festival.application_templates.create(
                        name="Заявка мероприятия"
                    )
                    event_title = FormField.objects.create(
                        festival=festival,
                        template=event_template,
                        field_type="text",
                        label="Название мероприятия",
                        is_required=True,
                        in_application_name=True,
                    )
                    FormField.objects.create(
                        festival=festival,
                        template=event_template,
                        field_type="textarea",
                        label="Описание мероприятия",
                        order=1,
                    )
                    for owner, title, app_status in (
                        (participants[0], "Мастерская персонажей", "active"),
                        (participants[1], "Вечер ролевых игр", "draft"),
                    ):
                        application = Application.objects.create(
                            owner=owner,
                            festival=festival,
                            template=event_template,
                            status=app_status,
                            was_submitted=app_status == "active",
                        )
                        ApplicationAnswer.objects.create(
                            application=application, field=event_title, value=title
                        )
                validate_demo_links(festival)
                self.stdout.write(f"Создан фестиваль и анкеты: {name}")

        self.stdout.write(self.style.SUCCESS("Демо-данные подготовлены."))
