# Сервер WorldStore на Debian

Руководство для обслуживания установки через Docker Compose. Первый запуск и тестовый стенд — в [infra/README.md](../infra/README.md). Для работы с записями достаточно [веб-клиента](client.md) или [MCP](mcp.md). Журнал Бортового журнала имеет [отдельный порядок](journal-sources.md).

Используйте чистую Bash-сессию. Из памятки установки возьмите `envfile` (абсолютный путь, `600`), `project`, `origin` (HTTPS без `/` в конце), `ca` (доверенный сертификат). Файл окружения исполняется как Bash — не выводите его содержимое и не включайте трассировку.

## Диагностика

```bash
bash infra/ws.sh "$envfile" status
docker compose -p "$project" --env-file "$envfile" -f infra/compose.yaml ps -a
curl -fsS --max-time 10 --ssl-no-revoke --cacert "$ca" "$origin/health"
docker compose -p "$project" --env-file "$envfile" -f infra/compose.yaml logs --no-color --since 15m --tail 100 api db
(cd src && sha256sum --quiet -c ../release.sha)
df -h; df -i
```

Ожидается: `api` и `db` в состоянии `healthy`, `/health` → `{"ok":true}` (проверка RLS и БД). У БД нет опубликованного порта. Healthcheck в Compose идёт каждые 30 секунд; три неудачи подряд переводят контейнер в `unhealthy` (обнаружение ~1,5 минуты). Показатели панели сверяйте с `docker stats`.

Сборщик `infra/monitor.py` (cron раз в минуту) пишет `private/monitor.json` и `monitor-history.json`; панель скрывает показатели старше 150 секунд. API ведёт ограниченный `data/events.jsonl` (до 256 КиБ, затем `events.old`): время, тип, код, длительность, категория — без URL, заголовков и ключей.

| Признак | Проверка |
|---|---|
| Нет контейнеров | Узел, контекст Docker, `project`, `envfile`; не запускайте новую пустую установку |
| БД не готова | Место, права `pg`, версия PostgreSQL; не инициализируйте каталог повторно |
| API не готов при живой БД | Сертификат, права `private/`, роль `ws`, SQL-схема |
| Клиент не подключается, локально работает | Адрес, порт, SAN сертификата, доверенный `ca.crt` клиента |
| 401/403 | Тип входа (v1/v3/Journal), срок и отзыв ключа, пространство и ID |
| 404/409 | Версия, `at`, видимость, курсор `sync` |
| Вложение не открывается | Версия записи, права, файл на диске, сверка `integrity.json` |

## Сертификат и продление

Рабочая установка использует приватный CA (10 лет) и листовой сертификат на 90 дней в `$WS_STATE_DIR/private`:

- `ca.crt`/`ca.key` — корневой CA; клиентам (MCP `caFile`, «Доверенные корневые» Windows, телефон) раздаётся только `ca.crt`;
- `server.crt`/`tls.key` — листовой сертификат с SAN `IP:127.0.0.1, DNS:localhost`;
- `tls.san` — конфиг расширений; `ca.srl` — серийник.

Первичный переход: `bash infra/init-ca.sh "$envfile" "IP:..."; bash infra/ws.sh "$envfile" stop && bash infra/ws.sh "$envfile" up` (старая пара сохраняется в `private/cert-backup-*`). Продление: `infra/renew-cert.sh "$envfile"` в cron раз в неделю — если до конца < 20 дней, перевыпускает листовой сертификат, атомарно заменяет файлы и перезапускает API. Healthcheck и watchdog используют `ca.crt`, если он есть, иначе `server.crt`.

Проверка: `openssl x509 -in "$WS_STATE_DIR/private/server.crt" -noout -subject -issuer -enddate -ext subjectAltName`.

## Доступ

Ключами v3 управляет только владелец:

```json
{"name":"demo-review","read":["demo"],"write":[],"ids":["demo.goal","demo.check"]}
```

`POST /v3/tokens` (201: `token` показывается один раз, сохраните в защищённый файл), `GET /v3/tokens`, `DELETE /v3/tokens/{digest}` (204). Для нового коннектора: выпустите ограниченный ключ, пропишите [MCP](mcp.md), проверьте `worldstore_me`, чтение разрешённой записи и отказ на закрытой. Ротация: сначала проверьте новый ключ, затем отзовите старый и пересоберите кэш клиента. При утечке отзывайте немедленно.

Обычный ключ v3 не открывает `journal` и не пишет в `legacy`; для v1 и моста — свои ключи ([compatibility.md](compatibility.md)). После восстановления старой копии проверьте, не ожили ли отозванные ключи.

## Резервирование

Основной способ — инкрементальные зашифрованные снимки `restic` через `infra/restic_backup.py`. В снимок входят дамп PostgreSQL, `data/`, `private/` и env; API на время снятия снимка кратко останавливается и затем запускается снова. Файлы в `data/files` уже неизменяемые и адресуются по SHA-256, поэтому restic один раз сохраняет большие файлы, а затем добавляет только новые. При неизменных файлах дневной снимок занимает порядка 0,5 МБ. Политика хранения — 7 дневных и 2 недельных снимка.

На хосте должен быть установлен `restic` (в Debian: `apt install restic`) и защищённый ключ-пароль (абсолютный путь, права `600`, не менее 32 байт; копию ключа храните вне сервера). В примере используется `$HOME/worldstore/backup.key`; можно указать и отдельный `restic.key`. Для временной схемы репозиторий можно держать на том же сервере, но вне `state`, например в `$HOME/backups/restic`. Позже этот же репозиторий можно использовать по SFTP с основного сервера без переноса данных.

```bash
envfile="$HOME/worldstore/live.env"
key="$HOME/worldstore/backup.key"
repo="$HOME/backups/restic"
cd "$HOME/worldstore/src"

python3 -B infra/restic_backup.py init "$envfile" "$repo" "$key"
python3 -B infra/restic_backup.py backup "$envfile" "$repo" "$key"
python3 -B infra/restic_backup.py snapshots "$envfile" "$repo" "$key"
python3 -B infra/restic_backup.py check "$envfile" "$repo" "$key"
```

Для расписания подходит cron:

```cron
17 3 * * * umask 077; python3 -B "$HOME/worldstore/src/infra/restic_backup.py" backup "$HOME/worldstore/live.env" "$HOME/backups/restic" "$HOME/worldstore/backup.key" >> "$HOME/worldstore/restic-backup.log" 2>&1
```

Раз в месяц полезно запускать полную проверку чтения всех данных: `check ... --read-data`. При переходе на удалённый сервер достаточно заменить `repo` на SFTP-адрес вида `sftp:user@backup-host:/home/user/backups/restic`; ключ и существующие снимки остаются прежними.

Прежний самодостаточный архив (`pg_dump`, `data/`, `private/` и env в `.tar.gz.gpg`) сохранён для ручной выгрузки и приложения Windows. Его ручной запуск:

```bash
archive="$backup_dir/ws-$(date -u +%Y%m%dT%H%M%SZ).tar.gz.gpg"
bash infra/ws.sh "$envfile" backup "$keyfile" "$archive"
test -s "$archive"; sha256sum "$archive"
```

Для ручного бэкапа на Windows используйте [client/backup-windows](../client/backup-windows/README.md): кнопка создаёт и проверяет архив на сервере, скачивает по SSH, сверяет SHA-256 и удаляет временную копию. Ключ восстановления хранится на ПК под DPAPI. Держите копию ключа отдельно от архивов.

## Восстановление в изоляции

Восстанавливайте только на отдельном проекте/порту, не подключая живых клиентов.

Для снимка restic:

```bash
trial="ws-restore-$(date -u +%Y%m%d%H%M%S)"
state="$restore_dir/$trial"
python3 -B infra/restic_backup.py restore "$repo" "$key" latest "$state" "$trial" 28743
bash infra/ws.sh "$state/restore.env" status
curl -fsS --ssl-no-revoke --cacert "$state/private/server.crt" https://127.0.0.1:28743/health
```

`restic_backup.py restore` восстанавливает снимок во временный каталог, поднимает отдельную БД, восстанавливает дамп одной транзакцией, сверяет вложения с историей (`verify_files`) и запускает API на loopback. Ожидается `verified_files == files`.

Для прежнего архива `.tar.gz.gpg` используйте:

```bash
trial="ws-restore-$(date -u +%Y%m%d%H%M%S)"
state="$restore_dir/$trial"
bash infra/rollback.sh "$archive" "$keyfile" "$state" "$trial" 28743
```

`rollback.sh` дополнительно проверяет SHA-256 архива и распакованных файлов. В обоих случаях сверьте число версий/записей/файлов и ключей в восстановленной БД, откройте старую версию записи и вложение, проверьте ограниченный доступ. После проверки остановите пробный проект (`docker compose ... down`), удалите/защитите временные каталоги.

## Обновление и откат

1. Зафиксируйте ревизию, образы, конфигурацию, длительность простоя и критерий отмены.
2. Проверьте сборку и обновление на одноразовом PostgreSQL/стенде; для смены мажорной версии PostgreSQL нужен отдельный план переноса.
3. Остановите запись, сделайте и проверьте финальную резервную копию, сохраните прежние образы (`docker tag ...`) и исходники.
4. После обновления файлов в `src/` на сервере пересоздайте манифест `release.sha` по фактическому содержимому и проверьте его — без этого проверка исходников будет сравнивать новые файлы со старыми хешами:

```bash
cd "$HOME/worldstore/src"
find . -type f ! -path '*/__pycache__/*' -printf '%P\0' | LC_ALL=C sort -z | xargs -0 sha256sum > ../release.sha.tmp
chmod 600 ../release.sha.tmp && mv ../release.sha.tmp ../release.sha
sha256sum --quiet -c ../release.sha
```

5. Из корня новой версии: `bash infra/ws.sh "$envfile" build && bash infra/ws.sh "$envfile" up && bash infra/ws.sh "$envfile" status`, затем `/health`.
6. Проверьте чтение/запись, историю, вложение, ограниченный ключ, панель и клиентское устройство. При отказе верните прежний образ/код, а при изменении схемы — восстановите копию в изоляции; не запускайте два экземпляра на одном `pgdata`.

Отчёт владельцу: время, версии до/после, простой, что проверено, дата последней проверенной копии и оставшиеся риски. Без секретов и личных данных.
