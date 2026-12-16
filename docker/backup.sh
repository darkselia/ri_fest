#!/bin/sh
set -eu
umask 077

update=false
if [ "${1:-}" = --update ]; then
    update=true
    shift
fi

mkdir -p backups
lock=backups/.backup-lock
if ! mkdir "$lock" 2>/dev/null; then
    printf '%s\n' 'Копирование или обновление уже запущено либо осталась блокировка backups/.backup-lock.' >&2
    exit 1
fi

staging=
resume=
cleanup() {
    result=$?
    if [ -n "$resume" ]; then
        # Start the same containers without starting Compose dependencies again.
        if ! docker start $resume >&2; then
            printf 'Не удалось запустить контейнеры после копирования:\n%s\n' "$resume" >&2
            result=1
        fi
    fi
    if [ -n "$staging" ]; then
        rm -f "$staging/database.dump" "$staging/content.tar" || result=1
        rmdir "$staging" || result=1
    fi
    rmdir "$lock" || result=1
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

if "$update"; then
    docker compose "$@" build web >&2
fi

running_migration=$(docker compose "$@" ps --status running -q migrate)
if [ -n "$running_migration" ]; then
    printf '%s\n' 'Дождитесь завершения миграций перед копированием.' >&2
    exit 1
fi
writers=$(docker compose "$@" ps --status running --status restarting -q web worker beat)
docker compose "$@" exec -T db sh -ec 'pg_isready -q -U "$DB_USER" -d "$DB_NAME"'
staging=$(mktemp -d backups/.in-progress.XXXXXX)
destination="backups/$(date -u +%Y%m%dT%H%M%SZ)-${staging##*.}"

resume=$writers
docker compose "$@" stop --timeout 120 web worker beat >&2

docker compose "$@" exec -T db sh -ec \
    'pg_dump -U "$DB_USER" -Fc "$DB_NAME"' > "$staging/database.dump"
docker compose "$@" run --rm -T --no-deps --pull never --entrypoint sh web -ec \
    'tar -C "$CONTENT_MEDIA_ROOT" -cf - .' > "$staging/content.tar"

mv -T "$staging" "$destination"
staging=
printf '%s\n' "$destination"

if "$update"; then
    # The schema can change even when migration fails. Keep old processes stopped.
    resume=
    if ! docker compose "$@" up --no-deps --no-build --force-recreate \
        --exit-code-from migrate migrate >&2; then
        printf 'Миграция завершилась ошибкой. Web, Worker и Beat остаются остановленными. Копия перед миграцией: %s\n' "$destination" >&2
        exit 1
    fi
    docker compose "$@" up -d --no-deps --no-build --force-recreate --wait web worker beat >&2
fi
