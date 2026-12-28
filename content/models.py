import hashlib
import json

from django.db import models

from .storage import PrivateContentStorage, content_file_path


def settings_revision(settings):
    data = [
        settings.pk,
        settings.name,
        settings.title,
        settings.logo_id,
        settings.favicon_id,
        settings.privacy_operator,
        settings.privacy_contact,
        list(
            settings.links.order_by("pk").values_list(
                "pk", "placement", "title", "page_id", "url", "position", "visible"
            )
        )
        if settings.pk
        else [],
    ]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


class ContentFile(models.Model):
    name = models.CharField("Название", max_length=255)
    original_name = models.CharField("Имя файла", max_length=255, editable=False)
    file = models.FileField(
        "Файл", upload_to=content_file_path, storage=PrivateContentStorage()
    )
    created_at = models.DateTimeField("Загружен", auto_now_add=True)

    class Meta:
        verbose_name = "файл"
        verbose_name_plural = "файлы"
        ordering = ("-created_at", "-pk")

    def __str__(self):
        return self.original_name


class ContentTableSheet(models.Model):
    file = models.ForeignKey(
        ContentFile, on_delete=models.CASCADE, related_name="table_sheets"
    )
    version = models.PositiveIntegerField()
    position = models.PositiveIntegerField()
    title = models.CharField(max_length=255)
    html = models.TextField()

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(
                fields=("file", "position"), name="content_one_table_sheet_position"
            )
        ]


class Page(models.Model):
    slug = models.SlugField("Адрес", max_length=120, unique=True)
    published_slug = models.SlugField(
        max_length=120, unique=True, null=True, editable=False
    )
    is_home = models.BooleanField("Главная страница", default=False, editable=False)
    revision = models.PositiveBigIntegerField(default=0, editable=False)

    class Meta:
        verbose_name = "страница"
        verbose_name_plural = "страницы"
        constraints = [
            models.UniqueConstraint(
                fields=["is_home"],
                condition=models.Q(is_home=True),
                name="content_single_home_page",
            )
        ]

    def __str__(self):
        draft = self.versions.filter(state=PageVersion.State.DRAFT).first()
        return draft.title if draft else self.slug


class PageVersion(models.Model):
    class State(models.TextChoices):
        DRAFT = "draft", "Черновик"
        PUBLISHED = "published", "Опубликована"

    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name="versions")
    state = models.CharField("Состояние", max_length=9, choices=State.choices)
    title = models.CharField("Заголовок", max_length=255)
    login_required = models.BooleanField("Только для авторизованных", default=False)

    class Meta:
        verbose_name = "версия страницы"
        verbose_name_plural = "версии страниц"
        constraints = [
            models.UniqueConstraint(
                fields=["page", "state"], name="content_one_version_per_state"
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=["draft", "published"]),
                name="content_valid_page_version_state",
            ),
        ]


class PageBlock(models.Model):
    class Kind(models.TextChoices):
        TEXT = "text", "Текст"
        IMAGE = "image", "Изображение"
        FILE = "file", "Файл"
        TABLE = "table", "Таблица"
        FESTIVAL = "festival", "Фестиваль"

    version = models.ForeignKey(
        PageVersion, on_delete=models.CASCADE, related_name="blocks"
    )
    position = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=Kind.choices)
    title = models.CharField(max_length=255, blank=True)
    visible = models.BooleanField(default=True)
    text = models.TextField(blank=True)
    description = models.CharField(max_length=255, blank=True)
    image_height = models.PositiveIntegerField(null=True, blank=True)
    file = models.ForeignKey(
        ContentFile, null=True, blank=True, on_delete=models.PROTECT
    )
    festival = models.ForeignKey(
        "festivals.Festival", null=True, blank=True, on_delete=models.SET_NULL
    )

    count_template = models.ForeignKey(
        "applications.ApplicationTemplate",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name="Шаблон для подсчёта анкет",
    )

    class Meta:
        ordering = ("position", "pk")

    def __str__(self):
        return (
            f"{self.version.page} — {self.get_kind_display()} "
            f"({self.version.get_state_display()})"
        )


class SiteSettings(models.Model):
    name = models.CharField("Название сайта", max_length=120, default="Название сайта")
    title = models.CharField("Титул", max_length=160, default="Добро пожаловать")
    privacy_operator = models.CharField(
        "Оператор персональных данных", max_length=255, blank=True
    )
    privacy_contact = models.CharField(
        "Контакт по персональным данным", max_length=255, blank=True
    )
    logo = models.ForeignKey(
        ContentFile,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="site_logo",
        verbose_name="Логотип",
    )
    favicon = models.ForeignKey(
        ContentFile,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="site_favicon",
        verbose_name="Иконка сайта",
    )

    @property
    def default_privacy_operator(self):
        return f"организаторы сайта «{self.name}»"

    @property
    def default_privacy_contact(self):
        return (
            "По вопросам обработки персональных данных обращайтесь "
            f"к организаторам сайта «{self.name}»."
        )

    class Meta:
        verbose_name = "настройки сайта"
        verbose_name_plural = "настройки сайта"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(pk=1), name="content_one_site_settings"
            )
        ]

    def __str__(self):
        return "Настройки сайта"


class SiteLink(models.Model):
    class Placement(models.TextChoices):
        HEADER = "header", "Шапка"
        FOOTER = "footer", "Футер"

    settings = models.ForeignKey(
        SiteSettings, on_delete=models.CASCADE, related_name="links"
    )
    placement = models.CharField(
        "Расположение", max_length=6, choices=Placement.choices
    )
    title = models.CharField("Название", max_length=120)
    page = models.ForeignKey(
        Page, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Страница"
    )
    url = models.CharField("Адрес", max_length=2000, blank=True)
    position = models.PositiveIntegerField("Порядок", default=0)
    visible = models.BooleanField("Показывать", default=True)

    class Meta:
        verbose_name = "ссылка"
        verbose_name_plural = "ссылки"
        ordering = ("position", "pk")

    def __str__(self):
        return self.title
