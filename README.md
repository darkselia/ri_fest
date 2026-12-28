# РИ-фест

Сайт Сибирского фестиваля ролевых игр «РИ-фест». Участники подают анкеты и выбирают услуги. Организаторы
управляют фестивалями, формами, оплатой, архивом и публичными страницами, выгружают ответы в XLSX и
получают уведомления по почте.

Проект использует Django с серверными шаблонами и формами, Django Admin с Unfold, PostgreSQL, Celery, Redis,
CSS и JavaScript.

## Первый запуск

Понадобится Docker с Compose. Выполняйте команды из корня проекта в PowerShell.

1. Если файла `.env` ещё нет, скопируйте [`.env.example`](.env.example) в `.env`.
2. Заполните `DJANGO_SECRET_KEY`, `DB_PASSWORD` и `POSTGRES_ADMIN_PASSWORD`. Используйте разные пароли для
   приложения и администратора PostgreSQL. Для локального запуска оставьте `DJANGO_DEBUG=True` и настройки Mailpit.
3. Соберите образ и запустите сервисы.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail up --build -d
```

Сервис `migrate` применит миграции перед запуском сайта. По умолчанию адреса доступны с этого компьютера.

| Сервис                              | Адрес                                                 |
|-------------------------------------|-------------------------------------------------------|
| Сайт                                | [localhost:8081](http://localhost:8081/)              |
| Django Admin                        | [localhost:8081/admin/](http://localhost:8081/admin/) |
| Mailpit                             | [localhost:8025](http://localhost:8025/)              |
| SMTP Mailpit для локального клиента | `127.0.0.1:1025`                                      |
| PostgreSQL для локального клиента   | `127.0.0.1:5432`                                      |
| Redis для локального клиента        | `127.0.0.1:6379`                                      |

Для первого входа в Admin создайте суперпользователя.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec web python manage.py createsuperuser
```

См. [настройки окружения, почту, команды организаторов и демоданные](docs/DEVELOPMENT.md).

## Повседневные команды

| Действие                                                   | Команда                                                                                          |
|------------------------------------------------------------|--------------------------------------------------------------------------------------------------|
| Запустить окружение, применить изменения Compose           | `docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail up -d`                    |
| Посмотреть состояние сервисов                              | `docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail ps -a`                    |
| Посмотреть журнал сайта и фоновых задач                    | `docker compose -f compose.yaml -f compose.dev.yaml logs --tail=100 web worker beat`             |
| Применить новые миграции                                   | `docker compose -f compose.yaml -f compose.dev.yaml exec web python manage.py migrate --noinput` |
| Перезапустить Django                                       | `docker compose -f compose.yaml -f compose.dev.yaml restart web`                                 |
| Перезапустить Worker и Beat после изменений фонового кода  | `docker compose -f compose.yaml -f compose.dev.yaml restart worker beat`                         |
| Остановить локальные сервисы                               | `docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail stop`                     |
| Запустить остановленные контейнеры с прежней конфигурацией | `docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail start`                    |

Django автоматически перечитывает исходники. После изменений Dockerfile, зависимостей или переводов из
`locale/` повторите команду первого запуска с `--build`. Данные сохраняются в
[именованных томах](docs/DEVELOPMENT.md#файлы-cms-и-тома).

## Проверки

[Руководство по проверкам](docs/TESTING.md) описывает выборочные тесты и полный прогон на SQLite и PostgreSQL.
Команды проверки и точечного форматирования шаблонов, CSS и JavaScript приведены в
[разделе о форматировании](docs/TESTING.md#форматирование).

## Развёртывание

[Инструкция для рабочего сервера](docs/DEPLOYMENT.md) описывает настройку HTTPS, прокси, SMTP, миграции и обновление.

## Резервное копирование и проверка восстановления

[Руководство по резервным копиям](BACKUP.md) описывает создание пары «база и файлы CMS»
и проверку восстановления в отдельную базу и том.

## Правила разработки

Требования к изменениям и выбору проверок приведены в [AGENTS.md](AGENTS.md).
