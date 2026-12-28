# Развёртывание РИ-феста

В production Django работает через Gunicorn в Docker, вместе с PostgreSQL, Redis, Celery Worker и Beat. Nginx или Caddy
установлен на сервере и обслуживает HTTPS и статику. Для запуска используйте `../compose.yaml` и `compose.prod.yaml`.

## Сервер и переменные окружения

Каталог `/var/www/ri-fest/static` предназначен только для собранной статики Django. При старте web команда
`collectstatic --clear --noinput` очищает каталог и собирает статику заново. Изображения фестиваля из `../static/brand`,
включая оригиналы, доступны по прямым адресам. Загруженные через CMS файлы хранятся отдельно в томе `content_data`.
Исходная таблица размещения хранится в `assets/` и доступна на сайте через CMS после публикации. После обновления
проверьте, что `/static/brand/ri-fest-2027-avatar-1024.webp` и `/static/img/favicon.svg` открываются, а
`/static/brand/ri-fest-2027-lodging.xlsx` возвращает 404. Если прокси кешировал старые адреса, очистите его кеш
отдельно.

Команды ниже выполняются на Linux из корня проекта. Подготовьте Docker Engine 28 или новее, Docker Compose, домен и
доступ к действующему Nginx или Caddy. DNS домена должен указывать на сервер. Порты 80 и 443 обслуживает прокси,
Gunicorn публикуется на
loopback. [Документация Docker о публикации портов](https://docs.docker.com/engine/network/port-publishing/).

При первом запуске скопируйте [пример](../.env.prod.example) в `.env.prod` с правами `600`.

```sh
install -m 600 .env.prod.example .env.prod
```

- `SITE_URL` — публичный HTTPS-адрес без порта и пути, например `https://fest.example.org`. Из него берутся имя хоста
  для Django и прокси и адрес для ссылок в письмах.
- `PROD_WEB_PORT` — свободный порт на `127.0.0.1`. По умолчанию `8081`. Если он занят, укажите другой, например `18081`.
- `DJANGO_SECRET_KEY`, `DB_PASSWORD` и `POSTGRES_ADMIN_PASSWORD` — три разных секрета. Для каждого можно отдельно
  выполнить `openssl rand -hex 32`. Если пароль SMTP содержит `$`, заключите его в одинарные кавычки в `.env.prod`.
- `DB_HOST=db` и `DB_PORT=5432` — адрес PostgreSQL внутри сети Compose. `DB_NAME` и `DB_USER` задают имя базы и роль
  приложения. Для стандартного запуска подойдут значения из примера.
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` и `DEFAULT_FROM_EMAIL` заполняются по данным
  почтового провайдера. Для STARTTLS обычно используют порт 587 и `EMAIL_USE_TLS=True`. Для SMTP с TLS при подключении
  обычно используют порт 465 и `EMAIL_USE_SSL=True`. Одновременно включайте только один из этих режимов.

## Первое развёртывание и PostgreSQL

Этот раздел описывает запуск на новом сервере. Для действующего сайта
используйте [порядок обновления](#обновление-и-резервное-копирование) и сохраняйте имя Compose-проекта, чтобы
подключались существующие тома. В новом терминале определите функцию заново.

```sh
prod_compose() {
    docker compose --env-file .env.prod -p ri-fest-prod \
        -f compose.yaml -f compose.prod.yaml "$@"
}

prod_compose config --quiet
sudo install -d -m 0755 -o 57439 -g 57439 /var/www/ri-fest/static
prod_compose build web
prod_compose up -d db redis
```

При первом запуске на пустом томе [скрипт инициализации](../docker/init-db.sql) создаёт роль `DB_USER` и базу `DB_NAME`,
которой владеет эта роль. Django подключается с `DB_PASSWORD`. Пароль `POSTGRES_ADMIN_PASSWORD` относится к
администратору PostgreSQL `postgres`. Повторный запуск с заполненным томом использует существующую базу и
роли. [Инициализация официального образа PostgreSQL](https://hub.docker.com/_/postgres).

При переносе действующего сайта восстановите [резервную копию](../BACKUP.md) в новую пустую базу и новый том файлов на
целевом сервере. Подставьте путь к каталогу копии и выполните команды до миграций.

```sh
backup_dir=/path/to/backup
prod_compose cp "$backup_dir/database.dump" db:/tmp/ri-fest-import.dump
prod_compose exec -T db sh -ec \
    'pg_restore -U "$DB_USER" --no-owner --exit-on-error -d "$DB_NAME" /tmp/ri-fest-import.dump'
prod_compose run --rm -T --no-deps --entrypoint sh web -ec \
    'tar -C "$CONTENT_MEDIA_ROOT" -xf -' < "$backup_dir/content.tar"
prod_compose exec -T db rm -f /tmp/ri-fest-import.dump
```

Сначала примените миграции, затем запустите приложение.

```sh
prod_compose run --rm migrate
prod_compose run --rm --no-deps web python manage.py prepare_table_cache
prod_compose up -d
prod_compose ps -a
```

Успешный `migrate` завершается с кодом 0. `web` собирает CSS и JavaScript в `/var/www/ri-fest/static`. Загруженные файлы
лежат в томе `content_data` и выдаются через Django с проверкой доступа.

Команда `prepare_table_cache` заранее подготавливает опубликованные таблицы, в том числе после переноса существующей
базы. Она не изменяет исходные файлы; если её не запустить, таблица подготовится при первом открытии страницы. После
обновления приложения можно повторно выполнить `prod_compose exec -T web python manage.py prepare_table_cache`.

## Суперпользователь Django

```sh
prod_compose exec web python manage.py createsuperuser
```

Введите email и пароль администратора в терминале. После подключения прокси войдите по адресу `/admin/` на домене сайта.
Аккаунт хранится в PostgreSQL. При переносе существующей базы используйте уже созданный
аккаунт. [Команда createsuperuser](https://docs.djangoproject.com/en/6.0/ref/django-admin/#createsuperuser).

Для поиска файлов без записи в библиотеке выполните `prod_compose exec -T web python manage.py audit_content_storage`.
Команда показывает файлы старше часа и ничего не удаляет; файлы библиотеки учитываются даже без использования на
страницах. Перед ручной очисткой проверьте результат и наличие резервной копии.

## Конфигурация прокси на сервере

Для конфига прокси используйте адрес сайта и порт из работающего проекта.

```sh
site_url=$(prod_compose exec -T web python manage.py shell --no-imports -c 'from django.conf import settings; print(settings.SITE_URL)')
site_host=${site_url#https://}
site_host=${site_host%/}
web_upstream=$(prod_compose port web 8081)
```

Оба шаблона рассчитаны на прокси, который принимает запросы клиентов напрямую. Он передаёт Django `X-Real-IP` из адреса
непосредственного подключения и `X-Forwarded-Proto` из фактической схемы запроса. Оставьте порт Gunicorn привязанным к
loopback. Если перед прокси появится CDN или балансировщик, проверьте источник IP на новом
маршруте. [Настройка доверенного HTTPS-прокси в Django](https://docs.djangoproject.com/en/6.0/ref/settings/#secure-proxy-ssl-header)

### Nginx

Подготовьте сертификат для домена через используемый на сервере способ выпуска и обновления сертификатов. В шаблоне
указаны пути Let's Encrypt. Если сервер хранит сертификаты иначе, подставьте свои пути в `ssl_certificate` и
`ssl_certificate_key`. Установите конфиг сайта в каталог, который подключается действующим
`nginx.conf`. [Настройка HTTPS в Nginx](https://nginx.org/en/docs/http/configuring_https_servers.html).

```sh
sed -e "s|@SITE_HOST@|$site_host|g" -e "s|@WEB_UPSTREAM@|$web_upstream|g" \
    docker/host-proxy/nginx.conf.template \
    | sudo tee /etc/nginx/conf.d/ri-fest.conf >/dev/null
sudo nginx -t && sudo systemctl reload nginx
```

### Caddy

Добавьте отдельный файл сайта. Подключите его директивой `import /etc/caddy/sites/ri-fest.caddy` в основном Caddyfile,
если конфиг ещё не подключается через общий шаблон. Caddy получит TLS-сертификат после применения конфига при доступном
домене. Шаблон использует ограничение тела запроса `request_body`, доступное в Caddy 2.10 и новее; проверьте версию
перед
применением. [Запуск Caddy как системного сервиса](https://caddyserver.com/docs/running). [Ограничение тела запроса в Caddy](https://caddyserver.com/docs/caddyfile/directives/request_body).

Nginx и Caddy в подготовленных шаблонах ограничивают тело запроса 25 МиБ. Файлы библиотеки ограничены 20 МиБ на файл,
данные одного редактора — 1 000 000 байт UTF-8, а текстовая часть запроса Django — 2,5 МиБ. Браузер проверяет размер
формы до отправки и сохраняет открытый ввод при превышении. Учтите ограничения перед CDN или балансировщиком, если они
установлены. Отдельной квоты на общий объём файлов нет; следите за свободным местом тома `content_data` и размером
резервных копий.

```sh
sudo install -d /etc/caddy/sites
sed -e "s|@SITE_URL@|$site_url|g" -e "s|@WEB_UPSTREAM@|$web_upstream|g" \
    docker/host-proxy/Caddyfile.template \
    | sudo tee /etc/caddy/sites/ri-fest.caddy >/dev/null
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile \
    && sudo systemctl reload caddy
```

## Проверка после запуска

```sh
prod_compose exec -T web python manage.py check --deploy
curl -I "http://$site_host/accounts/login/"
curl -I "$site_url/accounts/login/"
curl -I "$site_url/static/accounts/auth.css"
```

HTTP должен перенаправлять на HTTPS. Страница входа и CSS должны отвечать кодом 200. Войдите в Admin. Проверьте, что
загруженные файлы открываются согласно правам страницы. Отправьте письмо восстановления пароля на тестовый адрес под
вашим контролем и проверьте ссылку в письме. Для уведомлений организатора подтвердите его email и включите подписку в
кабинете.

В `check --deploy` возможны предупреждения W005 и W021. Проект включает HSTS для домена сайта на один час. HSTS для
поддоменов и preload зависят от конфигурации домена.

Проверяйте запуск Worker и одного экземпляра Beat командой `prod_compose ps`. Для диагностики используйте
`prod_compose logs --tail=100 web worker beat` и журнал прокси. Beat запускает синхронизацию фестивалей и обработку
очереди уведомлений.

## Обновление и резервное копирование

Для обычного резервного копирования выполните из корня проекта следующую команду. Она остановит web, Worker и Beat на
время создания обеих копий, поэтому сайт временно будет недоступен. На время копирования или обновления отложите ручные
миграции и команды, которые меняют БД или файлы.

```sh
sh docker/backup.sh --env-file .env.prod -p ri-fest-prod \
    -f compose.yaml -f compose.prod.yaml
```

В режиме копирования скрипт выводит путь к готовому каталогу с `database.dump` и `content.tar` и запускает сервисы,
которые работали до паузы. Это восстановление состояния выполняется и при ошибке копирования. Храните и восстанавливайте
оба файла одной парой. При репетиции восстановления выполните `audit_content_storage` с восстановленной БД и томом:
команда проверяет отсутствие физических файлов и наличие лишних, ничего не удаляет и возвращает ошибку при потерянном
файле. См. [порядок проверки резервной копии](../BACKUP.md#проверка-резервной-копии).

Для выкладки используйте `--update`. Запланируйте окно обслуживания. Сборка проходит при работающем сайте. Затем скрипт
останавливает web, Worker и Beat, создаёт согласованную копию перед миграцией и применяет миграции новым образом. После
успешной миграции он пересоздаёт и запускает web, Worker и Beat из нового
образа. [Параметры запуска Compose](https://docs.docker.com/reference/cli/docker/compose/up/)

```sh
sh docker/backup.sh --update --env-file .env.prod -p ri-fest-prod \
    -f compose.yaml -f compose.prod.yaml
```

Если миграция завершилась ошибкой, web, Worker и Beat остаются остановленными. Посмотрите `prod_compose logs migrate` и
сохраните путь к копии перед первым запуском миграции. Проверьте состояние схемы, прежде чем исправить миграцию и
повторить выкладку. Для возврата к предыдущему выпуску с несовместимой схемой восстановите эту пару копий в отдельную БД
и том и проверьте её с предыдущей версией приложения. После успешного обновления
выполните [проверку запуска](#проверка-после-запуска).

Для возврата через преобразования HTML в `applications.0018_info_rich_text` и `content.0005_convert_markdown_to_html`
нужна копия до обновления. Django считает обе миграции необратимыми. `applications.0006_unified_service_type`
останавливает обратный переход при наличии объединённых услуг, поскольку прежний тип восстановить нельзя. Миграция
`notifications.0006_remove_legacy_preferences` удаляет старые таблицы настроек уведомлений; при обратном переходе их
данные восстанавливаются только из копии. Обратные операции `noop` в миграциях групп, подписок и финансовых снимков не
восстанавливают прежние данные. При восстановлении копии база и файлы возвращаются к моменту её создания, поэтому
отдельно учтите изменения, внесённые после обновления.

При принудительном завершении скрипта проверьте `prod_compose ps -a`, этап обновления и результат миграции. Когда
убедитесь, что операция завершилась, уберите пустую блокировку `backups/.backup-lock`. Если миграция успела начаться,
перед запуском сайта сначала проверьте схему.
Периодически [проверяйте восстановление](../BACKUP.md#проверка-резервной-копии) в отдельную базу и том.

После смены `PROD_WEB_PORT` или `SITE_URL` заново сформируйте конфиг прокси из фактического адреса и перечитайте его.
Для изменения паролей уже созданных ролей используйте PostgreSQL, затем обновите соответствующие значения в `.env.prod`
и пересоздайте сервисы через `prod_compose up -d`. Именованные тома сохраняют данные при обычном останове, а
`down --volumes` удаляет их.
