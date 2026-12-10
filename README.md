# РИ-фест

Сайт регистрации на Сибирский фестиваль ролевых игр «РИ-фест»: Django, PostgreSQL, серверные шаблоны и формы, Django Admin с оформлением django-unfold, обычные CSS и JavaScript.

## Документация и текущий объём

Сайт поддерживает аккаунты, регистрацию на несколько фестивалей, настраиваемые анкеты и услуги, учёт оплаты и тарифов, архив, XLSX, редактируемые публичные страницы и уведомления организаторов по почте.

## Подготовка один раз

1. В корне проекта создайте `.env` по образцу [.env.example](.env.example).
2. Заполните `DJANGO_SECRET_KEY`, `DB_PASSWORD` и `POSTGRES_ADMIN_PASSWORD`. Пароли приложения и администратора БД должны различаться. Значения со знаком `$` заключайте в одинарные кавычки.
3. Для локальной разработки оставьте `DJANGO_DEBUG=True` и почтовые настройки Mailpit.
4. Для доступа с другого устройства добавьте IP или имя Docker-хоста в `DJANGO_ALLOWED_HOSTS` (через запятую).

### Переменные окружения

Настройки разработки приведены в [.env.example](.env.example), настройки сервера — в [.env.prod.example](.env.prod.example). Compose подставляет значения из `.env` при создании конфигурации, а значения из окружения запускающей оболочки имеют приоритет. Django также читает `.env` при непосредственном запуске. После изменения настроек контейнеров выполните `docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail up -d`: `restart` и `start` не применяют новую конфигурацию.

| Переменная | Назначение и значение для Docker по умолчанию |
| --- | --- |
| `DJANGO_SECRET_KEY` | Обязательный секрет Django; используйте собственное случайное значение. |
| `DJANGO_DEBUG` | Режим отладки, `True` для разработки; вне разработки используйте `False`. |
| `DJANGO_ALLOWED_HOSTS` | Допустимые имена и IP для разработки, через запятую: `localhost,127.0.0.1,[::1]`. Production Compose берёт хост из `SITE_URL`. |
| `DJANGO_TRUST_PROXY_HTTPS` | По умолчанию `False`. Включайте только за доверенным HTTPS-прокси, который перезаписывает `X-Forwarded-Proto` и закрывает прямой доступ к Django. |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD` | База, роль и пароль приложения: `ri_fest`, `ri_fest` и обязательный пароль. |
| `POSTGRES_ADMIN_PASSWORD` | Обязательный пароль администратора PostgreSQL при инициализации тома. |
| `DB_HOST`, `DB_PORT` | Адрес PostgreSQL **из контейнера**: `db` и `5432`. Для внешней БД укажите её адрес и порт. |
| `DB_TEST_NAME` | Отдельная база PostgreSQL для тестов: `ri_fest_test`. Имя должно заканчиваться на `_test` и отличаться от `DB_NAME`. |
| `CELERY_BROKER_URL` | Адрес Redis из контейнеров приложения: `redis://redis:6379/0`. |
| `CONTENT_MEDIA_ROOT` | Абсолютный путь внутри контейнера к файлам страниц: `/var/lib/ri-fest/content`. Здесь же монтируется том `content_data`. |
| `EMAIL_HOST`, `EMAIL_PORT` | SMTP-сервер и порт из контейнера: `mailpit`, `1025`. |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Необязательные логин и пароль SMTP; по умолчанию пустые. |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL` | Режимы SMTP, оба по умолчанию `False`; одновременно включать нельзя. |
| `SITE_URL` | Публичный адрес сайта для прокси, проверки хоста и ссылок в письмах. В production укажите HTTPS-адрес без порта и пути, например `https://fest.example.org`. Для локальной почты можно указать `http://localhost:8081`. |
| `DEFAULT_FROM_EMAIL` | Адрес отправителя; пример — `no-reply@ri-fest.invalid`. |
| `DEV_WEB_PORT`, `DEV_DB_PORT`, `DEV_REDIS_PORT` | Внешние порты сайта, PostgreSQL и Redis: `8081`, `5432`, `6379`. |
| `DEV_MAILPIT_WEB_PORT`, `DEV_MAILPIT_SMTP_PORT` | Внешние порты интерфейса Mailpit и его SMTP: `8025`, `1025`. |

`DEV_*_PORT` используются только с `compose.dev.yaml` и меняют порт на компьютере, не порт внутри Docker. Например, при `DEV_DB_PORT=5433` приложение продолжает обращаться к `db:5432`, а клиент на компьютере — к `localhost:5433`. Порты публикуются на всех сетевых интерфейсах; ограничивайте доступ сетевым экраном.

С `DJANGO_DEBUG=False` Django перенаправляет HTTP на HTTPS, выставляет `Secure` для cookies сессии и CSRF и объявляет HSTS на один час для текущего хоста.

При изменении `CONTENT_MEDIA_ROOT` Compose подключает тот же том к новому пути внутри контейнера; содержимое тома не переносится в каталог проекта. Путь должен быть абсолютным и доступным пользователю `app` для записи. При новом томе и нестандартном пути проверьте права тома: каталог вне подготовленного в образе `/var/lib/ri-fest/content` может потребовать отдельной настройки владельца. Не меняйте путь одновременно с удалением тома; резервируйте файлы вместе с базой.

## Production: запуск на сервере

Используйте `compose.yaml` и `compose.prod.yaml`. Gunicorn работает в Docker, Nginx или Caddy — на сервере. Настройки PostgreSQL и SMTP, создание суперпользователя и подключение прокси описаны в [инструкции по развёртыванию](DEPLOYMENT.md).

## Dev: повседневная разработка

### Первый запуск

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail up --build -d
```

Команда собирает образ и запускает PostgreSQL, Redis, сайт, Celery worker, единственный Beat и Mailpit. Сервис `migrate` применяет миграции перед запуском приложения.

- Сайт: `http://<IP-компьютера>:8081/`; Django Admin: `http://<IP-компьютера>:8081/admin/`.
- Mailpit: `http://<IP-компьютера>:8025/`; SMTP для приложения и других устройств: <IP-компьютера>:1025`. 
- PostgreSQL: `<IP-компьютера>:5432` 
- Redis: `<IP-компьютера>:6379`.

### Следующие запуски

Если зависимости, Dockerfile и переводы не менялись, сборка не нужна:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail up -d
```

Исходники подключены в `/app` только для чтения, Django перезагружается автоматически. После изменения зависимостей или Dockerfile повторите команду первого запуска с `--build`. Переводы в `locale/` также требуют пересборки: скомпилированный каталог Admin хранится вне `/app`.

Если контейнеры были только остановлены командой `stop`, продолжить их работу без пересоздания можно командой `start`, приведённой ниже.

При необходимости принудительно перезапустить только Django, сохранив контейнер:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml restart web
```

После изменения фонового кода:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml restart worker beat
```

После добавления миграций:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec web python manage.py migrate --noinput
```

### Остановка и продолжение работы

Остановить существующие контейнеры, сохранив их и данные:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail stop
```

Запустить те же контейнеры:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-mail start
```

`restart` перезапускает существующие контейнеры, `up` создаёт или пересоздаёт их при необходимости, `down` удаляет контейнеры и сеть проекта. Обычный `down` сохраняет именованные тома; добавление `--volumes` удаляет и их данные.

PostgreSQL, Redis и расписание Beat хранятся в именованных томах. Изменение паролей в `.env` не меняет пароли уже созданных ролей PostgreSQL.

### Команды организаторов

Суперпользователь создаёт группы в Admin и добавляет в них пользователей. Каждая новая группа становится командой организаторов; её участники получают доступ сотрудника и работают только с фестивалями своей команды. При создании фестиваля выбирается команда; перенести существующий фестиваль и его анкеты может только суперпользователь. При удалении группы фестивали сохраняются без команды и доступны только суперпользователю до нового назначения.

Новая команда получает стандартный набор разрешений. Изменить его можно в Admin через «Аккаунты → Группы → Возможности группы». Разрешения из нескольких групп и личные разрешения пользователя складываются.

Открытые фестивали обычных команд доступны всем участникам. Фестивали команды «Тестовая» доступны только её членам и суперпользователю; участникам, исключённым из неё, их тестовые анкеты больше не показываются. Управлять общими страницами, файлами и настройками сайта могут организаторы РИ-феста и суперпользователь. Личная настройка «Видимость групп» в Admin скрывает выбранные команды только из списков суперпользователя и не меняет права других пользователей.

### Демо-данные

Команда наполняет только команду «Тестовая».

- `--mode reset --apply` удаляет все фестивали тестовой команды вместе с их анкетами, ответами и финансовыми данными, затем создаёт демонабор. Ссылки на удалённые фестивали в блоках страниц очищаются. Разрешён только при `DJANGO_DEBUG=True`; аккаунты и данные других команд сохраняются.
- `--mode add --apply` добавляет демоданные без удаления существующих фестивалей.
- `--mode refresh --apply` заменяет только фестивали, созданные этой командой в тестовой команде, вместе с их анкетами и связанными данными. Ручные тестовые фестивали и фестивали других команд сохраняются, даже если их названия совпадают.

Запуск выбранного режима:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec web python manage.py seed_demo_data --mode refresh --apply
```

## Проверки

Для уже запущенного dev-окружения:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec web python check.py
docker compose -f compose.yaml -f compose.dev.yaml --profile test run --rm tests
docker compose -f compose.yaml -f compose.dev.yaml exec web python manage.py makemigrations --check --dry-run
```

- `check.py`: Django check, pytest на SQLite в памяти, Ruff и проверка форматирования без перезаписи.
- Сервис `tests`: все сценарии с маркером `pytest.mark.postgres` на отдельной PostgreSQL-базе `DB_TEST_NAME` (по умолчанию `ri_fest_test`), Redis и SMTP через Mailpit. Набор охватывает аккаунты, фестивали, оплату и конкурентные операции с анкетами. Новые сценарии, которым нужен PostgreSQL, также помечайте этим маркером: профиль `test` подхватит их автоматически и подключит нужные зависимости.
- `makemigrations --check --dry-run`: проверка соответствия моделей и миграций без создания файлов.

Загруженные файлы информационных страниц хранятся в отдельном Docker-томе `content_data`, вне публичных staticfiles.
Удаление тома удаляет загруженные файлы; пересоздание контейнера web их сохраняет.

Проверки выбираются по изменению согласно [AGENTS.md](AGENTS.md). Для правки документации приложение запускать не требуется; полный набор нужен при завершении контрольной точки и перед выпуском.

## Резервное копирование и проверка восстановления

### Создание резервной копии

Выполняйте из корня проекта при запущенном Docker Compose. В PowerShell задайте каталог для копии:

```powershell
$backupDir = Join-Path (Get-Location) "backups\$(Get-Date -Format 'yyyyMMdd-HHmmss')"
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
```

Создайте дамп базы внутри контейнера PostgreSQL и скопируйте его на компьютер:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec -T db sh -c 'pg_dump -U "$DB_USER" -Fc "$DB_NAME" -f /tmp/ri-backup.dump'
docker compose -f compose.yaml -f compose.dev.yaml cp db:/tmp/ri-backup.dump "$backupDir/database.dump"
docker compose -f compose.yaml -f compose.dev.yaml exec -T db rm -f /tmp/ri-backup.dump
```

Затем упакуйте содержимое Docker-тома и скопируйте архив в тот же каталог:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec -T web sh -c 'tar -C "$CONTENT_MEDIA_ROOT" -cf /tmp/ri-content-backup.tar .'
docker compose -f compose.yaml -f compose.dev.yaml cp web:/tmp/ri-content-backup.tar "$backupDir/content.tar"
docker compose -f compose.yaml -f compose.dev.yaml exec -T web rm -f /tmp/ri-content-backup.tar
```

Копия состоит из `database.dump` и `content.tar`. Ограничьте доступ к каталогу с копиями. Каталог `backups/` исключён из Git и контекста сборки Docker.

### Проверка резервной копии

В примере используются имена `ri_restore_check` для базы, `ri-restore-check` для тома и `ri-restore-files` / `ri-restore-web` для временных контейнеров. Перед запуском убедитесь, что эти имена свободны. Если нет — замените их во всех командах ниже. Выполняйте команды по порядку и переходите дальше только при успешном завершении предыдущей.

1. Создайте отдельную базу и восстановите в неё файл `database.dump` из резервной копии. Подставьте путь к каталогу с резервными файлами вместо `$backupDir`:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec -T db sh -c 'createdb -U postgres -O "$DB_USER" ri_restore_check'
docker compose -f compose.yaml -f compose.dev.yaml cp "$backupDir/database.dump" db:/tmp/ri-restore.dump
docker compose -f compose.yaml -f compose.dev.yaml exec -T db sh -c 'pg_restore -U "$DB_USER" --no-owner --exit-on-error -d ri_restore_check /tmp/ri-restore.dump'
```

2. Создайте временный том и распакуйте в него архив `content.tar` с загруженными файлами:

```powershell
docker volume create ri-restore-check
docker create --name ri-restore-files --user 0 -v ri-restore-check:/restore ri-fest-app:local sleep infinity
docker start ri-restore-files
docker cp "$backupDir/content.tar" ri-restore-files:/tmp/content.tar
docker exec ri-restore-files tar -C /restore -xf /tmp/content.tar
docker rm -f ri-restore-files
```

3. Запустите приложение с восстановленной базой и томом только для чтения. Оно будет доступно только на этом компьютере по адресу `http://127.0.0.1:18081/`:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml run -d --no-deps --name ri-restore-web -e DB_NAME=ri_restore_check -e CONTENT_MEDIA_ROOT=/restore -e DJANGO_DEBUG=True -e DJANGO_ALLOWED_HOSTS=127.0.0.1 -e DJANGO_TRUST_PROXY_HTTPS=False -e CELERY_BROKER_URL=memory:// -v ri-restore-check:/restore:ro -p 127.0.0.1:18081:8081 web /opt/venv/bin/python manage.py runserver 0.0.0.0:8081
```

Откройте адрес и проверьте страницу и загруженный файл. Для закрытой страницы войдите под аккаунтом из восстановленной копии. Это копия реальных данных: не публикуйте её в сети и не запускайте фоновые задачи.

После проверки удалите временные контейнеры, том и базу данных:

```powershell
docker rm -f ri-restore-web ri-restore-files
docker volume rm ri-restore-check
docker compose -f compose.yaml -f compose.dev.yaml exec -T db dropdb -U postgres ri_restore_check
docker compose -f compose.yaml -f compose.dev.yaml exec -T db rm -f /tmp/ri-restore.dump
```

## Отступы и dev-линтер

Обычный запуск только проверяет форматирование и показывает diff, ничего не перезаписывая:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools build lint
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm lint
```

Можно проверить только изменённые файлы, передав их аргументами:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm lint python tools/lint_format.py templates/admin/applications/edit.html static/js/admin_lists.js
```

Чтобы отформатировать все Django-шаблоны, JavaScript, CSS и Python-файлы проекта, добавьте `--write`:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm lint python tools/lint_format.py --write
```

Полная проверка также показывает старые расхождения форматирования. Правила Python-кода
дополнительно проверяются командой `ruff check` в `check.py`.

## Почта и подтверждение email

Для настоящей отправки заполните SMTP-переменные из [.env.example](.env.example): сервер, порт, логин, пароль, TLS/SSL и адрес отправителя. TLS и SSL одновременно не включаются. После изменения `.env` повторите `up -d` для выбранного режима и отдельно проверьте доставку. При использовании внешнего SMTP Mailpit не требуется.

В `ri_fest/settings.py` настройка `EMAIL_VERIFICATION_REQUIRED=False` разрешает вход после регистрации без подтверждения email. При `True` новый аккаунт сначала подтверждает адрес. Эта настройка не зависит от DEBUG и не задаётся через env. Она также определяет порядок смены email: сразу либо после подтверждения нового адреса.
