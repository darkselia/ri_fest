import json
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from applications.models import (
    ApplicationTemplate,
    FeePeriod,
    FormField,
    FormOption,
    ServiceOption,
)
from content.blocks import replace_blocks, serialize_blocks
from content.formats import IMAGE_EXTENSIONS
from content.models import (
    ContentFile,
    Page,
    PageBlock,
    PageVersion,
    SiteLink,
    SiteSettings,
    settings_revision,
)
from content.storage import delete_content_file
from content.table_cache import ensure_table_sheets
from festivals.models import Festival, OrganizerTeam

NAME = "РИ-фест 2027: Первый ролевой"
LODGING_HELP = "Стоимость рассчитывается по количеству ночёвок. Комнату согласуйте с главным организатором — Имя Фамилия «Ник» (пример)."
LODGING_INFO = '<p>Выберите комнату по <a href="/info/living/">схеме поселения</a> и согласуйте её с <a href="https://example.com/organizer">главным организатором</a> (ссылка-пример). Комнату указывает организатор.</p>'


def add_schema(festival):
    template = festival.application_templates.create(name="Заявка участника")

    def field(kind, label, **kwargs):
        return FormField.objects.create(
            festival=festival,
            field_type=kind,
            label=label,
            template=template,
            order=template.form_fields.count(),
            **kwargs,
        )

    field("info", "Добро пожаловать в анкету участника РИ-феста 2027")
    field(
        "text",
        "Ваши ФИО",
        is_required=True,
        help_text="Укажите фамилию, имя и отчество для регистрации на базе.",
    )
    field(
        "text",
        "Имя вашего персонажа",
        is_required=True,
        in_application_name=True,
        help_text="Так будет подписан ваш бейдж.",
    )
    age = field("single", "Ваш возраст")
    for order, label in enumerate(("<18", "19–29", "30–39", "40–49", "50–55", ">56")):
        FormOption.objects.create(field=age, label=label, order=order)
    field(
        "text",
        "Город",
        is_required=True,
        help_text="Город или другой населённый пункт, из которого вы прибыли.",
    )
    field(
        "text",
        "Контактный номер",
        help_text="Для оперативной связи организаторов с вами.",
    )
    field("text", "Ссылка на профиль ВК", help_text="Для оперативной связи.")
    field("boolean", "Вы впервые на РИ-фесте?")
    field("boolean", "Мастерили ли вы когда-нибудь ролевую игру любого формата?")
    lodging = field(
        "service",
        "Планируете ли вы проживать на базе?",
        help_text=LODGING_HELP,
    )
    for order, (label, day, price, opt_out) in enumerate(
        (
            ("Не буду проживать на базе", None, "0", True),
            ("С четверга на пятницу", date(2027, 1, 28), "2070", False),
            ("С пятницы на субботу", date(2027, 1, 29), "2070", False),
            ("С субботы на воскресенье", date(2027, 1, 30), "2070", False),
        )
    ):
        ServiceOption.objects.create(
            field=lodging,
            label=label,
            service_date=day,
            price=Decimal(price),
            is_opt_out=opt_out,
            order=order,
        )
    field(
        "info",
        "Схема поселения",
        help_text=LODGING_INFO,
    )
    meals = field(
        "service",
        "Планируете ли вы питаться в столовой?",
        help_text="Выберите приёмы пищи. Заявки принимаются до 22 января.",
    )
    options = (
        (28, "Четверг, ужин", "400"),
        (29, "Пятница, завтрак", "250"),
        (29, "Пятница, обед", "450"),
        (29, "Пятница, ужин", "400"),
        (30, "Суббота, завтрак", "250"),
        (30, "Суббота, обед", "450"),
        (30, "Суббота, ужин", "400"),
        (31, "Воскресенье, завтрак", "250"),
        (31, "Воскресенье, обед", "450"),
    )
    for order, (day, label, price) in enumerate(options):
        ServiceOption.objects.create(
            field=meals,
            label=label,
            service_date=date(2027, 1, day),
            price=Decimal(price),
            order=order,
        )
    ServiceOption.objects.create(
        field=meals,
        label="Не буду питаться в столовой",
        is_opt_out=True,
        order=len(options),
    )
    field(
        "textarea",
        "Комментарий к заявке",
        help_text="Всё, что вы хотите сообщить организаторам дополнительно.",
    )
    fee = field("datefee", "Организационный взнос")
    for ends_on, amount in (
        (date(2026, 11, 30), "1300"),
        (date(2027, 1, 10), "1400"),
        (date(2027, 1, 27), "1600"),
        (None, "1800"),
    ):
        FeePeriod.objects.create(field=fee, ends_on=ends_on, amount=Decimal(amount))

    return template


PAGES = json.loads(r"""[
  {
    "slug": "rules",
    "title": "Правила участия",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "text",
        "title": "Возраст и регистрация",
        "text": "<p>Мероприятие 18+. Участие несовершеннолетних возможно только после индивидуального согласования с главным организатором.</p><p>После оплаты взноса участник получает бейдж и информационный пакет. Ресепшен работает круглосуточно.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "На территории",
        "text": "<p>Курение, кальян и вейп внутри помещений запрещены. Курите только в специально отведённых местах на улице. При потере бейджа обратитесь на ресепшен.</p><p>Охрана и организаторы проверяют бейджи, помогают при опасных ситуациях и могут удалить нарушителя с территории. Следите за личными вещами и убирайте за собой мусор.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Разовое посещение",
        "text": "<p>Посещение одного мероприятия — 200 ₽. Гость сдаёт полный взнос на ресепшене; при возвращении в течение 30 минут после окончания выбранного мероприятия и готовности уехать возвращают сумму за вычетом 200 ₽. Иначе взнос считается полной оплатой участия.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  },
  {
    "slug": "contacts",
    "title": "Организаторы и контакты",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "text",
        "title": "Организаторы",
        "text": "<p>Направления организаторов фестиваля. Имена и ссылки на этой странице приведены для примера.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Главный организатор",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Командир Бригады А",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Открытие и заявка игр",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Шоу-блок, музыка и танцы",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Турнирный блок",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Семинары и лангедоки",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Интерактивный блок и площадки",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Ярмарка",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Дизайн, группа и сквозная игра",
        "text": "<p>Имя Фамилия «Ник» · <a href=\"https://example.com/organizer\">ВКонтакте</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Связь",
        "text": "<p><a href=\"https://example.com/group\">Группа ВКонтакте</a> · <a href=\"https://example.com/telegram\">Telegram-чат</a> · <a href=\"https://example.com/vk-chat\">VK-чат</a></p><p>По вопросам работы на ресепшене и в Бригаде А обращайтесь к главному организатору.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  },
  {
    "slug": "home",
    "title": "РИ-фест 2027: Первый ролевой",
    "home": true,
    "login_required": false,
    "blocks": [
      {
        "kind": "festival",
        "title": "РИ-фест 2027: Первый ролевой",
        "text": "<p>22-й Сибирский фестиваль ролевых игр</p><p><a href=\"/info/rules/\">Правила участия</a></p>",
        "description": "Эко-кемпинг «Солнечный», Красноярск, ул. Лесная, 2",
        "visible": true,
        "image_height": null,
        "asset": "ri-fest-2027-logo.webp"
      },
      {
        "kind": "text",
        "title": "О фестивале",
        "text": "<p>РИ-фест — фестиваль от друзей и для друзей, где встречаются, играют и вместе создают программу. Мы рады новым участникам и хотим сохранить тёплую атмосферу, чувство единства и вовлечённости.</p><p>Участники предлагают идеи, проводят мероприятия и помогают в подготовке. Организаторы обеспечивают регистрацию, размещение, расписание и координацию, а также помогают воплотить ваши предложения.</p><p>Фестиваль не преследует коммерческих целей. Если после мероприятия остаются средства, их направляют на будущие расходы и оборудование.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "text",
        "title": "Участникам",
        "text": "<p><a href=\"/info/living/\">Проживание</a> · <a href=\"/info/participants/\">Участникам</a> · <a href=\"/info/directions/\">Как добраться</a> · <a href=\"/info/rules/\">Правила участия · 18+</a></p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  },
  {
    "slug": "living",
    "title": "Проживание",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "text",
        "title": "",
        "text": "<p>Можно участвовать в фестивале без оплаты проживания и уезжать ночевать домой. Если решите остаться, проживание можно оплатить на месте.</p><p>По вопросам поселения и выбора комнаты обращайтесь к главному организатору <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a> (пример). Варианты ночёвок для расчёта: 28→29, 29→30 и 30→31 января.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      },
      {
        "kind": "table",
        "title": "",
        "text": "",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": "test-table.xlsx"
      }
    ]
  },
  {
    "slug": "about-festival",
    "title": "О фестивале",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "image",
        "title": "",
        "text": "",
        "description": "",
        "visible": true,
        "image_height": 300,
        "asset": "ri-fest-2027-cover.png"
      },
      {
        "kind": "text",
        "title": "",
        "text": "<p>Традиционно повторяем наши идеи и подход, чтобы не возникало вопросов и недопонимания.</p><ul><li><strong>РИ-фест — мероприятие от друзей и для друзей</strong> ради общего удовольствия от общения, участия и сотворчества.</li><li>РИ-фест не преследует коммерческих целей. Организаторы и службы не получают доход: они работают за еду и проживание. Если появляется прибыль, она идёт на авансовые выплаты и закупку оборудования длительного использования (рации, телефоны и другое).</li><li>Организаторы занимаются административными и хозяйственными вопросами: бытом участников, регистрацией, поселением, координацией мероприятий, расписанием и оформлением. Мы готовы помочь воплотить ваши идеи и дать возможность участвовать в подготовке, но не развлекаем участников по принципу «я заплатил за билет — развлекайте меня».</li><li>Если у вас есть идеи, деловые предложения или желание помочь — напишите нам сами. Мы не телепаты и не знаем обо всех и обо всём. Мы вместе хотим сделать хорошее мероприятие, поэтому претензии после события в духе «а чего мне не написали» или «я бы лучше сделал» бессмысленны и непродуктивны. Перед предложением помощи подумайте, действительно ли вы хотите сделать что-то полезное.</li><li>Организаторы стремятся не к количественному, а к качественному росту. Мы хотим сохранить тёплую атмосферу, чувство единства и вовлечённости. Мы рады новым участникам, если это люди, которые хотят участвовать и создавать фестиваль вместе.</li></ul>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  },
  {
    "slug": "participants",
    "title": "Участникам",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "text",
        "title": "",
        "text": "<h2>Даты и участие</h2><p>Регистрация начинается 1 октября 2026 года. Заезд — 28 января, в четверг, с 15:00. Открытие запланировано на 29 января, в пятницу, ориентировочно около 14:00. Фестиваль завершится 31 января, в воскресенье, после обеда.</p><h2>Питание</h2><ul><li>Завтрак — 250 ₽.</li><li>Обед — 450 ₽.</li><li>Ужин — 400 ₽.</li></ul><p>Варианты питания указываются отдельно для каждой даты и приёма пищи, например «Пятница, завтрак».</p><h2>Организационный взнос</h2><ul><li>До 30 ноября включительно — 1 300 ₽.</li><li>До 10 января включительно — 1 400 ₽.</li><li>До 27 января включительно — 1 600 ₽.</li><li>С 28 января и на месте — 1 800 ₽.</li></ul><p>Взнос, питание и проживание можно перечислять отдельно. Для одного мероприятия разовый визит стоит 200 ₽. Гость вносит полный взнос на ресепшене. Если он возвращается в течение 30 минут после выбранного мероприятия и готов уехать, ему возвращают сумму за вычетом 200 ₽. Если гость не возвращается, взнос считается полной оплатой участия. Этот порядок и возврат выполняются организаторами вручную.</p><h2>Возраст и правила на фестивале</h2><p><strong>Мероприятие 18+.</strong> Участие несовершеннолетних возможно только после индивидуального согласования с главным организатором.</p><ul><li>После оплаты взноса участник получает бейдж и информационный пакет с расписанием и другими материалами.</li><li>Ресепшен работает круглосуточно: там можно узнать информацию, уточнить расписание и сообщить о потерянных вещах.</li><li>Курение, кальян и вейп внутри помещений запрещены. Курить можно только в специально отведённых местах на улице.</li><li>Охрана и организаторы могут проверять бейдж. Если его нет, участника сопровождают на ресепшен. При потере бейджа обратитесь туда же.</li><li>К охране можно обращаться круглосуточно. При опасном или неадекватном поведении организаторы могут удалить нарушителя с территории и обратиться в полицию.</li><li>Следите за личными вещами: организаторы не отвечают за то, что оставлено без присмотра. Убирайте за собой мусор; урны и пакеты есть на базе и ресепшене.</li></ul>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  },
  {
    "slug": "directions",
    "title": "Как добраться",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "text",
        "title": "",
        "text": "<p>Эко-кемпинг «Солнечный» находится в Академгородке по адресу: Красноярск, ул. Лесная, 2 (в некоторых поисковых системах — 2г).</p><p>Вход на территорию и въезд автомобилей — через КПП № 1. <a href=\"https://example.com/map\">Карта КПП</a> (ссылка-пример). До остановки «Школа глухих» ходит автобус № 12; от остановки до базы около 5–7 минут пешком.</p><p>На подъезде будут указатели: вам нужна проходная, а не бассейн. После КПП идите в корпус 6 (2×2), он сразу слева. Ресепшен находится на втором этаже. Номер комнаты можно уточнить у организаторов или по указателям на месте.</p><p>Заезд — 28 января с 15:00, открытие — 29 января ориентировочно около 14:00.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  },
  {
    "slug": "festival-contacts",
    "title": "Контакты",
    "home": false,
    "login_required": false,
    "blocks": [
      {
        "kind": "text",
        "title": "",
        "text": "<h2>Организаторы</h2><p>Имена и ссылки на этой странице приведены для примера.</p><ul><li>Главный организатор — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Командир Бригады А — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Открытие и заявка игр — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Шоу-блок, музыка и танцы — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Турнирный блок — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Семинары и лангедоки — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Интерактивный блок и площадки — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Ярмарка — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li><li>Дизайн, группа и сквозная игра — <a href=\"https://example.com/organizer\">Имя Фамилия «Ник»</a></li></ul><h2>Общение</h2><p><a href=\"https://example.com/group\">Группа ВКонтакте</a> · <a href=\"https://example.com/telegram\">Telegram-чат</a> · <a href=\"https://example.com/vk-chat\">VK-чат</a></p><p>Отзывы участников: <a href=\"https://example.com/reviews/2022\">2022</a> · <a href=\"https://example.com/reviews/2023\">2023</a> · <a href=\"https://example.com/reviews/2024\">2024</a> · <a href=\"https://example.com/reviews/2025\">2025</a> · <a href=\"https://example.com/reviews/2026\">2026</a>.</p><h2>Фотовыставка и волонтёры</h2><p>Для фотовыставки можно отправить до десяти фотографий архивом на <a href=\"mailto:photo@example.com\">photo@example.com</a> с темой «Фотовыставка РИ-феста». Укажите имя или ник, город и названия игр в именах файлов. По вопросам работы на ресепшене и в Бригаде А обращайтесь к главному организатору.</p>",
        "description": "",
        "visible": true,
        "image_height": null,
        "asset": null
      }
    ]
  }
]""")


def add_event_schema(festival):
    template = ApplicationTemplate.objects.create(
        festival=festival, name="Заявка мероприятия"
    )
    questions = [
        (
            "info",
            "Заявка мероприятия",
            False,
            "Заполните анкету, чтобы предложить мероприятие для программы фестиваля.",
        ),
        (
            "text",
            "Название мероприятия",
            True,
            "Укажите короткое название для расписания и анонсов.",
        ),
        (
            "textarea",
            "Краткое описание мероприятия",
            False,
            "Расскажите, что будет происходить на мероприятии.",
        ),
        (
            "textarea",
            "Анонс мероприятия",
            True,
            "Подготовьте описание, которое поможет участникам решить, хотят ли они прийти.",
        ),
        (
            "text",
            "Продолжительность",
            True,
            "Укажите продолжительность с округлением до получаса.",
        ),
        (
            "text",
            "Подготовка",
            True,
            "Укажите, сколько времени нужно на подготовку и какая помощь организаторов понадобится.",
        ),
        (
            "textarea",
            "Необходимое материальное обеспечение",
            False,
            "Перечислите необходимую технику, мебель и материалы.",
        ),
        ("text", "Профиль ВКонтакте для связи", True, ""),
        ("text", "Номер телефона для связи", True, ""),
        (
            "text",
            "Ведущий мероприятия",
            True,
            "Укажите ведущих и ссылки на их профили ВКонтакте.",
        ),
        (
            "datetime",
            "Дата и время",
            True,
            "Укажите желаемые дату и время с учётом подготовки и уборки.",
        ),
        ("textarea", "Комментарий к заявке", False, ""),
    ]
    FormField.objects.bulk_create(
        [
            FormField(
                festival=festival,
                template=template,
                field_type=kind,
                label=label,
                is_required=required,
                help_text=help_text,
                order=order,
                in_application_name=order == 1,
            )
            for order, (kind, label, required, help_text) in enumerate(questions)
        ]
    )


NAVIGATION = (
    ("О фестивале", "about-festival"),
    ("Проживание", "living"),
    ("Участникам", "participants"),
    ("Как добраться", "directions"),
    ("Контакты", "festival-contacts"),
)
SOCIAL_LINKS = (
    ("ВКонтакте (пример)", "https://example.com/group"),
    ("Telegram-чат (пример)", "https://example.com/telegram"),
    ("VK-чат (пример)", "https://example.com/vk-chat"),
)


class Command(BaseCommand):
    help = "Подготовить фестиваль РИ-фест 2027 и опубликовать новые страницы сайта."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        team = OrganizerTeam.objects.filter(is_site=True).first()
        if team is None:
            raise CommandError("Не найдена команда организаторов РИ-феста.")
        if Festival.objects.filter(team=team).exists():
            raise CommandError(
                "У команды РИ-феста уже есть фестиваль. Начальное наполнение выполняется только один раз."
            )
        self.stdout.write(
            "Создать черновик фестиваля с двумя шаблонами анкет и опубликовать новые страницы."
        )
        if not options["apply"] or options["dry_run"]:
            return

        with transaction.atomic():
            site = SiteSettings.objects.select_for_update().filter(pk=1).first()
            approved_revision = settings_revision(site) if site else None
        if site is not None:
            self.stdout.write(
                "Настройки сайта уже существуют. Будут заменены название, титул, реквизиты, логотип, "
                "иконка и все ссылки шапки и футера. Остальные файлы не удаляются."
            )
            try:
                answer = input(
                    "Введите «перезаписать», чтобы продолжить, или нажмите Enter для отмены всего наполнения: "
                )
            except (EOFError, KeyboardInterrupt):
                raise CommandError(
                    "Начальное наполнение отменено. Данные не изменены."
                ) from None
            if answer.strip().casefold() != "перезаписать":
                raise CommandError("Начальное наполнение отменено. Данные не изменены.")

        saved_files = []
        try:
            with transaction.atomic():
                team = OrganizerTeam.objects.select_for_update().get(pk=team.pk)
                if Festival.objects.filter(team=team).exists():
                    raise CommandError(
                        "У команды РИ-феста уже есть фестиваль. Начальное наполнение выполняется только один раз."
                    )
                site, created = SiteSettings.objects.select_for_update().get_or_create(
                    pk=1, defaults={"name": "РИ-фест"}
                )
                if (None if created else settings_revision(site)) != approved_revision:
                    raise CommandError(
                        "Настройки сайта или ссылки изменились после начала запуска. "
                        "Наполнение отменено; запустите команду заново и подтвердите актуальные настройки."
                    )
                festival = Festival.objects.create(
                    team=team,
                    name=NAME,
                    start_date=date(2027, 1, 28),
                    end_date=date(2027, 1, 31),
                )
                participant_template = add_schema(festival)
                add_event_schema(festival)
                assets = {}

                def get_asset(name):
                    if name not in assets:
                        directory = (
                            "static/brand"
                            if name.lower().endswith(tuple(IMAGE_EXTENSIONS))
                            else "assets"
                        )
                        path = settings.BASE_DIR / directory / name
                        if not path.is_file():
                            raise CommandError(f"Не найден файл в {directory}: {name}")
                        asset = ContentFile(name=name, original_name=name)
                        with path.open("rb") as stream:
                            asset.file.save(name, File(stream), save=False)
                        saved_files.append((asset.file.storage, asset.file.name))
                        asset.save()
                        assets[name] = asset
                    return assets[name]

                pages = {}
                table_cache = {}
                for item in PAGES:
                    page = (
                        Page.objects.filter(is_home=True).first()
                        if item["home"]
                        else Page.objects.filter(slug=item["slug"]).first()
                    )
                    if page is None:
                        page = Page.objects.create(
                            slug=item["slug"], is_home=item["home"]
                        )
                        draft = PageVersion.objects.create(
                            page=page,
                            state=PageVersion.State.DRAFT,
                            title=item["title"],
                            login_required=item["login_required"],
                        )
                    else:
                        draft = page.versions.filter(
                            state=PageVersion.State.DRAFT
                        ).first()
                        if not (
                            item["home"]
                            and draft
                            and draft.title == "Главная"
                            and not draft.blocks.exists()
                            and not page.versions.filter(
                                state=PageVersion.State.PUBLISHED
                            ).exists()
                        ):
                            pages[item["slug"]] = page
                            continue
                        draft.title = item["title"]
                        draft.save(update_fields=["title"])
                    pages[item["slug"]] = page
                    for position, source in enumerate(item["blocks"]):
                        block = dict(source)
                        asset_name = block.pop("asset")
                        if asset_name:
                            block["file"] = get_asset(asset_name)
                        if block["kind"] == "table":
                            ensure_table_sheets(block["file"], table_cache)
                        if block["kind"] == "festival":
                            block["festival"] = festival
                            block["count_template"] = participant_template
                        PageBlock.objects.create(
                            version=draft, position=position, **block
                        )
                    if not page.is_home:
                        page.published_slug = page.slug
                        page.save(update_fields=["published_slug"])
                    published = PageVersion.objects.create(
                        page=page,
                        state=PageVersion.State.PUBLISHED,
                        title=draft.title,
                        login_required=draft.login_required,
                    )
                    replace_blocks(published, serialize_blocks(draft))

                site.name = "РИ-фест"
                site.title = "Сибирский фестиваль ролевых игр"
                site.privacy_operator = "организаторы РИ-феста"
                site.privacy_contact = "организаторам РИ-феста."
                site.logo = get_asset("ri-fest-2027-logo.webp")
                site.favicon = None
                site.save(
                    update_fields=[
                        "name",
                        "title",
                        "privacy_operator",
                        "privacy_contact",
                        "logo",
                        "favicon",
                    ]
                )
                site.links.all().delete()
                for placement in ("header", "footer"):
                    for position, (title, slug) in enumerate(NAVIGATION):
                        SiteLink.objects.create(
                            settings=site,
                            placement=placement,
                            title=title,
                            page=pages[slug],
                            position=position,
                        )
                for position, (title, url) in enumerate(
                    SOCIAL_LINKS, start=len(NAVIGATION)
                ):
                    SiteLink.objects.create(
                        settings=site,
                        placement="footer",
                        title=title,
                        url=url,
                        position=position,
                    )
        except Exception:
            for storage, name in saved_files:
                delete_content_file(storage, name)
            raise
        self.stdout.write(
            self.style.SUCCESS(
                "Новые страницы опубликованы. Проверьте цены перед публикацией фестиваля в Admin."
            )
        )
