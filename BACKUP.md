# Резервное копирование и проверка восстановления

Резервная копия состоит из двух файлов из одного каталога: `database.dump` с данными PostgreSQL и
`content.tar` с файлами CMS. Храните и восстанавливайте их вместе.

## Создание резервной копии

Для production
используйте [команду резервного копирования на сервере](docs/DEPLOYMENT.md#обновление-и-резервное-копирование).
Для локального стенда выполните команду из корня проекта в Linux или Git Bash.

```sh
sh docker/backup.sh -f compose.yaml -f compose.dev.yaml
```

Скрипт временно останавливает web, Worker и Beat, создаёт копию и запускает сервисы, которые работали до
паузы. Пока выполняется копирование, отложите ручные миграции и команды записи. Скрипт выводит путь к
готовому каталогу в `backups/`. Этот каталог исключён из Git и контекста сборки Docker.

## Восстановление после объединения привязок ВКонтакте

Перед применением миграций `notifications.0008–0009` и `accounts.0009` создайте и проверьте резервную копию базы. Переход удаляет сведения о прежних привязках и версиях доставок. Для возврата поднимите предыдущую версию приложения с базой, восстановленной из копии. Сначала проверьте восстановление в отдельной базе по инструкции ниже. При переключении остановите сайт, Worker, Beat и бот. Изменения, накопленные в рабочей базе после создания копии, нужно сохранить и сверить отдельно.

## Проверка резервной копии

Этот пример предназначен для проверки на локальном стенде. Запустите PostgreSQL и Redis
[локальной среды](README.md#первый-запуск). Команды выполняйте в PowerShell из корня проекта.

Проверьте, что имена `ri_restore_check` для базы, `ri-restore-check` для тома и `ri-restore-files` и
`ri-restore-web` для контейнеров свободны. Если они заняты, выберите новые имена и подставьте их во все
команды, включая очистку. Для копии реальных данных оставьте доступ только с текущего компьютера и
не запускайте фоновые задачи. Переходите к следующей команде только после успешного завершения предыдущей.

### Восстановить базу

В `$backupDir` укажите каталог, который вывел скрипт копирования.

```powershell
$backupDir = 'backups/20261210T120000Z-abc123'
docker compose -f compose.yaml -f compose.dev.yaml exec -T db sh -c 'createdb -U postgres -O "$DB_USER" ri_restore_check'
docker compose -f compose.yaml -f compose.dev.yaml cp "$backupDir/database.dump" db:/tmp/ri-restore.dump
docker compose -f compose.yaml -f compose.dev.yaml exec -T db sh -c 'pg_restore -U "$DB_USER" --no-owner --exit-on-error -d ri_restore_check /tmp/ri-restore.dump'
```

### Распаковать файлы в новый том

```powershell
docker volume create ri-restore-check
docker create --name ri-restore-files --user 0 -v ri-restore-check:/restore ri-fest-app:local sleep infinity
docker start ri-restore-files
docker cp "$backupDir/content.tar" ri-restore-files:/tmp/content.tar
docker exec ri-restore-files tar -C /restore -xf /tmp/content.tar
docker rm -f ri-restore-files
```

### Сверить базу с файлами

```powershell
docker compose -f compose.yaml -f compose.dev.yaml run --rm -T --no-deps -e DB_NAME=ri_restore_check -e CONTENT_MEDIA_ROOT=/restore -v ri-restore-check:/restore:ro web python manage.py audit_content_storage
```

Команда перечисляет лишние и отсутствующие файлы. Если есть отсутствующие, она завершается с ошибкой.
В этом случае проверьте, что выбрана согласованная пара `database.dump` и `content.tar`, прежде чем
восстанавливать рабочий сайт. Параметр `--min-age-hours` ограничивает поиск лишних файлов по возрасту.
Отсутствующие файлы проверяются сразу.

### Открыть восстановленный сайт

```powershell
docker compose -f compose.yaml -f compose.dev.yaml run -d --no-deps --name ri-restore-web -e DB_NAME=ri_restore_check -e CONTENT_MEDIA_ROOT=/restore -e DJANGO_DEBUG=True -e DJANGO_ALLOWED_HOSTS=127.0.0.1 -e DJANGO_TRUST_PROXY_HTTPS=False -e CELERY_BROKER_URL=memory:// -e SITE_URL=http://127.0.0.1:18081 -v ri-restore-check:/restore:ro -p 127.0.0.1:18081:8081 web python manage.py runserver 0.0.0.0:8081
```

Откройте [http://127.0.0.1:18081/](http://127.0.0.1:18081/). Проверьте опубликованную страницу,
изображение, скачивание файла и переключение листов таблицы. Для закрытой страницы войдите под
аккаунтом из восстановленной копии.

### Удалить временные ресурсы

После проверки удалите только созданный для неё контейнер, том, отдельную базу и временный дамп.

```powershell
docker rm -f ri-restore-web
docker volume rm ri-restore-check
docker compose -f compose.yaml -f compose.dev.yaml exec -T db dropdb -U postgres ri_restore_check
docker compose -f compose.yaml -f compose.dev.yaml exec -T db rm -f /tmp/ri-restore.dump
```
