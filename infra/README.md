# Установка и стенд (Debian + Docker Compose)

Запускайте Bash от отдельной учётной записи с Docker Compose v2+, GNU coreutils, tar, OpenSSL, GnuPG и util-linux. Доступ к Docker равнозначен root. Env-файл читается как Bash — используйте только подготовленный администратором файл `600` вне репозитория. Не выводите содержимое env и полную конфигурацию Compose.

## Тестовый стенд

```bash
umask 077
mkdir -m 700 "$HOME/ws-qa"
envfile="$HOME/ws-qa/test.env"
bash infra/new-env.sh "$envfile" "$HOME/ws-qa/state"
bash infra/ws.sh "$envfile" build
bash infra/ws.sh "$envfile" test      # одноразовый проект ws-test
bash infra/ws.sh "$envfile" up
bash infra/ws.sh "$envfile" status
curl -fsS --cacert "$HOME/ws-qa/state/private/server.crt" https://127.0.0.1:18743/health
```

`new-env.sh` создаёт тестовые пароли, `owner.token`, самоподписанный сертификат на 30 дней и `journal.sha256`. `test` запускает pytest в одноразовом контейнере в сети тестовой БД без доступа к рабочим ключам; профиль включает Node.js. Для рабочей установки используйте [приватный CA](../docs/operations.md#сертификат-и-продление) и `infra/init-ca.sh`.

## Команды `ws.sh`

`build`, `init`, `up`, `stop` (только API), `status`, `audit`, `test`, `migrate DIR`, `verify DIR`, `backup KEY DEST`. Env-файл должен быть абсолютным путём, `600`, принадлежать вам. Для `backup` нужен независимый ключ ≥32 байт (`600`) и новый путь архива; архив шифруется AES-256 и включает `db.dump`, `data/`, `private/` и env. Это прежний полный ручной архив; плановые копии делает `infra/restic_backup.py` (см. ниже).

## Репетиция переноса v1

Создайте отдельные env/состояние через `new-env.sh`, задайте уникальные `WS_PROJECT`, `WS_TARGET=runtime`, свободный `WS_PORT`, `WORLDSTORE_BIND=127.0.0.1`. Положите в `private/` проверенные `clients.json`, `tls.key`, `server.crt`, `journal.sha256`; `owner.token` одинаковый у сервера и владельца; сертификат должен включать `127.0.0.1`.

```bash
bash infra/ws.sh "$envfile" build
bash infra/ws.sh "$envfile" migrate "$snapshot"   # world.sqlite + world.sqlite.files
bash infra/ws.sh "$envfile" verify "$snapshot"
bash infra/ws.sh "$envfile" audit
bash infra/ws.sh "$envfile" up
```

Миграция рассчитана на пустую БД. Сравните отчёты `migrate`/`verify` (включая SHA-256) до первой записи. `audit` проверяет профили доступа и выдачу с одноразовыми ключами. Роль API — `ws` без SUPERUSER/BYPASSRLS; административные пароли использует только init/migrate.

## Манифест исходников на сервере

После обновления файлов в каталоге `src/` рабочей установки пересоздайте `release.sha` по фактическому содержимому и проверьте его:

```bash
cd "$HOME/worldstore/src"
find . -type f ! -path '*/__pycache__/*' -printf '%P\0' | LC_ALL=C sort -z | xargs -0 sha256sum > ../release.sha.tmp
chmod 600 ../release.sha.tmp && mv ../release.sha.tmp ../release.sha
sha256sum --quiet -c ../release.sha
```

Проверка `sha256sum --quiet -c ../release.sha` должна выполняться после каждого деплоя; старый манифест после обновления файлов всегда даёт ложные сообщения о повреждении.

## Копии и восстановление

Храните ключ отдельно от архива; для финальной копии остановите запись и завершите загрузки.

Для WorldStore 3 основной способ — `infra/restic_backup.py` (нужен установленный `restic`):

```bash
python3 -B infra/restic_backup.py init "$envfile" "$repo" "$key"
python3 -B infra/restic_backup.py backup "$envfile" "$repo" "$key"
python3 -B infra/restic_backup.py check "$envfile" "$repo" "$key" --read-data
python3 -B infra/restic_backup.py restore "$repo" "$key" latest "$new_state" "ws-restore-..." 28743
```

Снимок включает `db.dump`, `state.env`, `data/` и `private/`, шифруется restic и хранится по правилу 7 дневных + 2 недельных. На время снятия снимка API кратко останавливается. `repo` может быть локальным абсолютным путём или SFTP-адресом; ключ — файл `600` не менее 32 байт.

Прежний полный архив v3 создаёт `ws.sh backup`, восстановление — `infra/rollback.sh` (см. [operations.md](../docs/operations.md#восстановление-в-изоляции)). Архив v1 создаёт `infra/backup-v1.sh`, проверка — `verify-v1.sh`. Не используйте `docker compose down -v` и не запускайте два экземпляра на одном `pgdata`.
