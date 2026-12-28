# Проверки проекта

Команды выполняются из корня проекта в PowerShell. Объём проверки зависит от изменения. Правила выбора
приведены в [AGENTS.md](../AGENTS.md#проверки).

## Связанные тесты

Подставьте нужные пути. Для этих команд должен работать локальный контейнер `web`.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml exec -T web python -m pytest -q --ds=ri_fest.settings_test tests/content/test_pages.py
docker compose -f compose.yaml -f compose.dev.yaml exec -T web ruff check content/views.py
docker compose -f compose.yaml -f compose.dev.yaml exec -T web ruff format --check content/views.py
```

Для правок шаблонов, CSS и JavaScript также откройте изменённую страницу в браузере. Для ограничений и
блокировок БД используйте PostgreSQL в изолированном проекте, описанном ниже. Чтобы выбрать часть сценариев,
передайте путь теста, сохранив параметры `-m postgres --ds=ri_fest.settings_test_postgres --reuse-db`.

## Полная проверка перед выпуском

1. Создайте `../.env.test` по [примеру](.env.example). Заполните `DJANGO_SECRET_KEY`, `DB_PASSWORD` и
   `POSTGRES_ADMIN_PASSWORD` вымышленными значениями. Оставьте `DJANGO_DEBUG=True`.
2. Укажите `DB_NAME=ri_fest_checks`, `DB_TEST_NAME=ri_fest_checks_test`, `DB_HOST=db`, `DB_PORT=5432`,
   `CELERY_BROKER_URL=redis://redis:6379/0`, `EMAIL_HOST=mailpit` и `EMAIL_PORT=1025`.
   Оставьте логин и пароль SMTP пустыми, TLS и SSL выключенными.
3. Выполняйте команды в оболочке без экспортированных настроек рабочего сервера. Значения в оболочке
   имеют приоритет над `../.env.test`.

Отдельный Compose-проект `ri-fest-checks` использует собственную сеть и тома. Базовый `../compose.yaml`
не публикует порты PostgreSQL, Redis и Mailpit на компьютере.

```powershell
function checks { docker compose --env-file .env.test -p ri-fest-checks -f compose.yaml @args }
$runOptions = @('--rm', '-T', '-v', "${PWD}:/app:ro", '-e', 'PYTEST_ADDOPTS=-o cache_dir=/tmp/pytest-cache')

# Соберите образ при первом запуске и после изменений Dockerfile, зависимостей или переводов.
checks build web

checks run @runOptions --no-deps -e DJANGO_SETTINGS_MODULE=ri_fest.settings_test -e RUFF_CACHE_DIR=/tmp/ruff-cache web python check.py
checks --profile test run @runOptions tests
checks run @runOptions --no-deps web python manage.py makemigrations --check --dry-run --settings=ri_fest.settings_test
```

- [`../check.py`](../check.py) последовательно запускает Django check, pytest на SQLite в памяти, Ruff и проверку
  форматирования. При сбое выполнение останавливается. Сценарии с маркером `postgres` на SQLite пропускаются.
- Сервис `tests` поднимает PostgreSQL, Redis и Mailpit. [Инициализация](../docker/init-db.sql) создаёт
  отдельную базу при первом запуске на пустом томе. `DB_TEST_NAME` должен отличаться от `DB_NAME` и завершаться
  на `_test`. Сервис переиспользует эту базу через `--reuse-db`. При смене имени базы используйте новый
  Compose-проект с пустым томом.
- `makemigrations --check --dry-run` проверяет соответствие моделей миграциям. Само обновление существующей
  базы проверяется отдельно.

Запустите форматтер проекта. Для сборки `lint` нужен образ `web`, собранный выше.

```powershell
docker compose --env-file .env.test -p ri-fest-checks -f compose.yaml -f compose.dev.yaml --profile dev-tools build lint
docker compose --env-file .env.test -p ri-fest-checks -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm -T --no-deps lint
```

Отдельно проверьте затронутые сценарии в браузере. В отчёте укажите выполненные проверки, пропуски и сбои.
После завершения остановите тестовые сервисы.

```powershell
checks --profile test stop db redis mailpit
```

## Форматирование

[`../tools/lint_format.py`](../tools/lint_format.py) проверяет Django-шаблоны через djLint, CSS и JavaScript через
beautifier, Python через Ruff. Если локальный образ `lint` ещё не собран, соберите его после образа `web`.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools build lint
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm -T --no-deps lint
```

Проверка по умолчанию показывает расхождения. Для проверки отдельных файлов передайте их пути.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm -T --no-deps lint python tools/lint_format.py templates/admin/applications/edit.html static/admin/editors/content_blocks.js
```

Режим `--write` изменяет файлы. Для точечной правки укажите путь.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm -T --no-deps lint python tools/lint_format.py --write static/admin/editors/content_blocks.js
```

Для форматирования всего проекта используйте команду без путей. Такой запуск затрагивает много файлов,
поэтому сначала согласуйте его.

```powershell
docker compose -f compose.yaml -f compose.dev.yaml --profile dev-tools run --rm -T --no-deps lint python tools/lint_format.py --write
```
