"""Django settings for the RI-fest project."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import environ
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import URLValidator
from django.templatetags.static import static
from django.urls import reverse_lazy
from django.utils.encoding import punycode

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, []),
)
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY")
if not SECRET_KEY.strip():
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must not be empty.")

DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")

SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else 3600
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
TRUST_PROXY_HTTPS = env.bool("DJANGO_TRUST_PROXY_HTTPS", default=False)
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if TRUST_PROXY_HTTPS else None
)

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "accounts.apps.AccountsConfig",
    "festivals.apps.FestivalsConfig",
    "applications.apps.ApplicationsConfig",
    "billing.apps.BillingConfig",
    "content.apps.ContentConfig",
    "notifications",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]


def can_manage_site(request):
    user = request.user
    return (
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and (
            user.is_superuser
            or user.groups.filter(organizer_team__is_site=True).exists()
        )
    )


UNFOLD = {
    "SITE_TITLE": "РИ-фест",
    "SITE_HEADER": "РИ-фест",
    "SITE_FAVICONS": [
        {"rel": "icon", "href": "/static/img/favicon.svg", "type": "image/svg+xml"}
    ],
    "STYLES": [
        lambda request: static("shared/theme.css"),
        lambda request: static("shared/components.css"),
        lambda request: static("admin/admin.css"),
        lambda request: static("admin/lists/admin_lists.css"),
        lambda request: static("admin/applications/admin_finance.css"),
    ],
    "SIDEBAR": {
        "navigation": [
            {
                "title": "Мероприятия",
                "items": [
                    {
                        "title": "Фестивали",
                        "icon": "festival",
                        "link": reverse_lazy("admin:festivals_festival_changelist"),
                        "permission": lambda request: any(
                            request.user.has_perm(f"festivals.{action}_festival")
                            for action in ("view", "add", "change", "delete")
                        ),
                    },
                    {
                        "title": "Анкеты",
                        "icon": "assignment",
                        "link": reverse_lazy(
                            "admin:applications_application_changelist"
                        ),
                        "active": lambda request: (
                            request.path.startswith(
                                str(
                                    reverse_lazy(
                                        "admin:applications_application_changelist"
                                    )
                                )
                            )
                            and not request.path.startswith(
                                str(
                                    reverse_lazy(
                                        "admin:applications_application_answers"
                                    )
                                )
                            )
                        ),
                        "permission": lambda request: request.user.has_perm(
                            "applications.view_application"
                        ),
                    },
                    {
                        "title": "Ответы анкет",
                        "icon": "table_chart",
                        "link": reverse_lazy("admin:applications_application_answers"),
                        "permission": lambda request: request.user.has_perm(
                            "applications.view_application"
                        ),
                    },
                ],
            },
            {
                "title": "Сайт",
                "items": [
                    {
                        "title": "Страницы",
                        "icon": "article",
                        "link": reverse_lazy("admin:content_page_changelist"),
                        "permission": lambda request: (
                            can_manage_site(request)
                            and any(
                                request.user.has_perm(f"content.{action}_page")
                                for action in ("view", "add", "change", "delete")
                            )
                        ),
                    },
                    {
                        "title": "Файлы",
                        "icon": "folder",
                        "link": reverse_lazy("admin:content_contentfile_changelist"),
                        "permission": lambda request: (
                            can_manage_site(request)
                            and any(
                                request.user.has_perm(f"content.{action}_contentfile")
                                for action in ("view", "add", "change", "delete")
                            )
                        ),
                    },
                    {
                        "title": "Настройки сайта",
                        "icon": "settings",
                        "link": reverse_lazy(
                            "admin:content_sitesettings_change", args=[1]
                        ),
                        "permission": lambda request: (
                            can_manage_site(request)
                            and any(
                                request.user.has_perm(f"content.{action}_sitesettings")
                                for action in ("view", "change")
                            )
                        ),
                    },
                ],
            },
            {
                "title": "Аккаунты",
                "items": [
                    {
                        "title": "Пользователи",
                        "icon": "person",
                        "link": reverse_lazy("admin:accounts_user_changelist"),
                        "permission": lambda request: request.user.is_superuser,
                    },
                    {
                        "title": "Группы",
                        "icon": "group",
                        "link": reverse_lazy("admin:auth_group_changelist"),
                        "permission": lambda request: any(
                            request.user.has_perm(f"auth.{action}_group")
                            for action in ("view", "add", "change", "delete")
                        ),
                    },
                    {
                        "title": "Видимость групп",
                        "icon": "visibility",
                        "link": reverse_lazy("admin_team_preference"),
                        "permission": lambda request: request.user.is_superuser,
                    },
                ],
            },
            {
                "title": "Уведомления",
                "items": [
                    {
                        "title": "События",
                        "icon": "notifications",
                        "link": reverse_lazy(
                            "admin:notifications_notificationevent_changelist"
                        ),
                        "permission": lambda request: (
                            request.user.is_active and request.user.is_superuser
                        ),
                    },
                    {
                        "title": "Доставки",
                        "icon": "outgoing_mail",
                        "link": reverse_lazy(
                            "admin:notifications_notificationdelivery_changelist"
                        ),
                        "permission": lambda request: (
                            request.user.is_active and request.user.is_superuser
                        ),
                    },
                ],
            },
        ],
    },
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "ri_fest.urls"

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.EmailVerificationBackend"]
LOGIN_URL = "accounts:login"
LOGOUT_REDIRECT_URL = "accounts:login"

# Set True to require confirmation. False signs new users in without confirmation.
EMAIL_VERIFICATION_REQUIRED = env.bool("EMAIL_VERIFICATION_REQUIRED", default="True")
SITE_URL = env.str("SITE_URL", default="").strip()
VK_REQUIRE_BOT_READY = True
VK_GROUP_ID = env.int("VK_GROUP_ID", default=0)
VK_COMMUNITY_TOKEN = env.str("VK_COMMUNITY_TOKEN", default="").strip()
if SITE_URL or not DEBUG:
    try:
        URLValidator(schemes=["http", "https"] if DEBUG else ["https"])(SITE_URL)
        origin = urlsplit(SITE_URL)
        port = origin.port
        if (
            origin.path not in ("", "/")
            or "?" in SITE_URL
            or "#" in SITE_URL
            or origin.username is not None
            or port == 0
            or (not DEBUG and port is not None)
        ):
            raise ValidationError("Expected a site origin")
    except (ValidationError, ValueError):
        raise ImproperlyConfigured(
            "SITE_URL должен быть адресом сайта без пути, параметров и учётных данных. "
            "Для production укажите HTTPS без порта, например https://example.com."
        ) from None
    hostname = origin.hostname
    site_host = f"[{hostname}]" if ":" in hostname else punycode(hostname)
    SITE_URL = f"{origin.scheme}://{site_host}"
    if port is not None:
        SITE_URL += f":{port}"
    if not ALLOWED_HOSTS:
        ALLOWED_HOSTS = [site_host]
EMAIL_VERIFICATION_TIMEOUT = 24 * 60 * 60
PASSWORD_RESET_TIMEOUT = 24 * 60 * 60

CACHES = {
    "auth": {
        "BACKEND": "ri_fest.cache.RateLimitRedisCache",
        "LOCATION": "redis://redis:6379/2",
        "KEY_PREFIX": "ri-fest-auth",
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2},
    },
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
}
AUTH_RATE_LIMITS = {
    "login": {"email_ip": (10, 900), "ip": (60, 900)},
    "register": {"ip": (10, 3600)},
    "mail": {"email": (3, 900), "ip": (20, 3600)},
}

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "content.context_processors.site_settings",
                "notifications.context_processors.notification_access",
            ],
        },
    },
]

WSGI_APPLICATION = "ri_fest.wsgi.application"

database = {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": env.str("DB_NAME", default=""),
    "USER": env.str("DB_USER", default=""),
    "PASSWORD": os.environ.get("DB_PASSWORD", ""),
    "HOST": env.str("DB_HOST", default="127.0.0.1"),
    "OPTIONS": {"connect_timeout": 5},
}
for variable, field in {
    "DB_NAME": "NAME",
    "DB_USER": "USER",
    "DB_PASSWORD": "PASSWORD",
    "DB_HOST": "HOST",
}.items():
    if not database[field].strip():
        raise ImproperlyConfigured(f"{variable} must not be empty.")

try:
    database["PORT"] = env.int("DB_PORT", default=5432)
except (TypeError, ValueError):
    raise ImproperlyConfigured("DB_PORT must be an integer from 1 to 65535.") from None
if not 1 <= database["PORT"] <= 65535:
    raise ImproperlyConfigured("DB_PORT must be an integer from 1 to 65535.")

DATABASES = {"default": database}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "ru"
FORMAT_MODULE_PATH = ["ri_fest.formats"]
LOCALE_PATHS = [Path("/opt/ri-fest/locale")]
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = Path("/var/lib/ri-fest/static")
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_ROOT = env.str("CONTENT_MEDIA_ROOT", default="/var/lib/ri-fest/content")

DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="no-reply@example.invalid")
email_use_tls = env.bool("EMAIL_USE_TLS", default=False)
email_use_ssl = env.bool("EMAIL_USE_SSL", default=False)
if email_use_tls and email_use_ssl:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be True.")

MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": env.str("EMAIL_HOST", default="mailpit"),
            "port": env.int("EMAIL_PORT", default=1025),
            "username": env.str("EMAIL_HOST_USER", default=""),
            "password": os.environ.get("EMAIL_HOST_PASSWORD", ""),
            "use_tls": email_use_tls,
            "use_ssl": email_use_ssl,
            "timeout": 10,
        },
    },
}

# The request-time calendar checks remain authoritative between scheduled runs.
CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", default="redis://127.0.0.1:6379/0")
CELERY_TIMEZONE = "UTC"
CELERY_ENABLE_UTC = True
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_IGNORE_RESULT = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Keep form data bounded independently of uploaded file bodies.
DATA_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
# Synchronize stored states hourly; requests check calendar boundaries immediately.
FESTIVAL_SYNC_INTERVAL_SECONDS = 3600
CELERY_BEAT_SCHEDULE = {
    "process-notification-outbox": {
        "task": "notifications.tasks.process_outbox",
        "schedule": 60,
        "options": {"expires": 60},
    },
    "enqueue-festival-reminders": {
        "task": "notifications.tasks.enqueue_festival_reminders",
        "schedule": 600,
        "options": {"expires": 600},
    },
    "sync-festival-states": {
        "task": "festivals.tasks.synchronize_festivals",
        "schedule": FESTIVAL_SYNC_INTERVAL_SECONDS,
        "options": {"expires": FESTIVAL_SYNC_INTERVAL_SECONDS},
    },
}
NOTIFICATION_UPDATE_DELAY_SECONDS = 30 * 60
