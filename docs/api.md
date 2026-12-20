# HTTP API WorldStore 3

Сервер: `uvicorn ws.main:app` за HTTPS. Проверка готовности — публичный `GET /health`. Запросы к данным — с заголовком `Authorization: Bearer <ключ>`; ключи в URL не передаются. Ответы содержат `Cache-Control: no-store`, интерактивная документация отключена. Протокол журнала — в [journal-sources.md](journal-sources.md).

## Настройка

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | PostgreSQL 16+ с ролью без SUPERUSER/BYPASSRLS; RLS на `ws_versions` обязательна |
| `WS_ADMIN_DATABASE_URL` | Администратор только для `python -m infra.init`; в рабочем API не задаётся (`WS_INIT_SQL=0`) |
| `WS_PRIVATE_DIR` | Каталог `/private`: токены, `clients.json`, сертификаты |
| `WS_OWNER_TOKEN_FILE` | Ключ владельца (32–512 печатных ASCII); без файла вход владельца отключён |
| `WS_CLIENTS_FILE` | Карта SHA-256 старых ключей v1 (`clients.json`) |
| `WS_FILES` | Каталог файлов CAS (по умолчанию `/data/files`); нужны жёсткие ссылки |
| `WS_MAX_FILE_BYTES` | Лимит файла, по умолчанию 1 ГиБ |

`python -m ws.db` применяет `ws/sql/*.sql` по порядку имён под блокировкой. При `WS_INIT_SQL=1` (стенд) это делает lifespan.

## Ключи и права

`GET /v3/me` → `id, name, role, owner, read, write, ids`. Владелец выпускает ключи:

```json
{"name":"import","read":["notes"],"write":["notes"],"ids":["note-1"],"expires_at":"2030-01-01T00:00:00Z"}
```

`POST /v3/tokens` → 201 `{token, digest}` (секрет показывается один раз). `GET /v3/tokens` — список, `DELETE /v3/tokens/{digest}` — отзыв (204). Без `write` ключ только читает; `write` должен входить в `read`; без `ids` доступны все записи разрешённых пространств, с `ids` проверяются и концы связей. Обычным ключам закрыты `*` и `journal`; `legacy` можно явно открыть на чтение. Доступ к записи включает её историю. Генерация ключей — `POST /v3/tokens`, пример в [operator.md](operator.md).

## Записи и версии

`POST /v3/commit` — 1–1000 операций с разными ID в одной транзакции (до 8 МиБ JSON):

```json
{"ops":[{"namespace":"notes","id":"note-1","expected":0,"kind":"record","title":"Пример","data":{"n":1}}],"key":"initial-note-1"}
```

`put` заменяет запись целиком. Пропущенный `expected` = 0 (только создание); для правки/удаления — текущая `version`, иначе 409 на весь пакет. Повтор с тем же `key` возвращает исходный результат. Ответ: `seq` и `items[{id,version}]`. Для `ws.table`, `ws.row`, `ws.view` используйте `/v3/tables`.

**Удаление** (`op: "delete"`, `id`, `namespace`, `expected`) для обычных пространств (не `legacy`/`journal`) физически стирает все версии из `ws_versions`, `ws_embeddings` и `ws_timeline`. Остаётся одно надгробие: `id`, `namespace`, `kind`, `version`, `seq`, время и исполнитель из `ws_commits`, `deleted=true`; остальные поля пусты. Старые срезы `at` дают 404, история заканчивается надгробием, восстановить ID нельзя. Файл удаляется, если его SHA-256 больше не упоминается ни в одной оставшейся версии. Связи на удалённый ID становятся невидимы. `legacy`/`journal` используют свои протоколы (`ws_erase_source` для оригинала журнала).

| GET | Результат |
|---|---|
| `/v3/records/{id}?at=10` | Версия на `seq` (включая `deleted`); без `at` — последняя |
| `/v3/records` | Живые записи: `namespace`, `kind`, `after` (ID), `at`, `limit` |
| `/v3/history/{id}` | Версии по возрастанию `seq`: `after`, `limit` |
| `/v3/timeline` | Срез `at`/`known_at`, период `event_from`/`event_until`, `valid_at`, фильтры, `after`, `limit`; ответ `{snapshot,items,next}` |
| `/v3/snapshot` | Текущая верхняя граница `seq` |
| `/v3/sync` | Изменения `{seq,items}`: `namespace`, `after`, `at`, `limit`; коммиты не делятся |

Для стабильной выгрузки закрепите `snapshot` как `at`; в `sync` передавайте полученный `seq` как `after`. `limit` 1–1000 (по умолчанию 100). Расширенный поиск — `POST /v3/search` ([tables.md](tables.md)).

## Файлы

`PUT /v3/files/{id}?namespace=notes&expected=0` — тело потоком байтов (не multipart), опционально `title`, `key`; ответ — результат commit и `sha256`. `GET /v3/files/{id}?at=<seq>` проверяет доступ к версии и отдаёт файл. Сервер целиком читает и сверяет SHA-256 при выдаче и повторной загрузке; несовпадение — 500 `corrupt_blob`. Подставить чужой `sha256` через общий commit нельзя. Неиспользуемые после обычного удаления объекты удаляются из CAS.

## Веб-клиент и маршруты UI

Статика: `/`, `/ui/{app.js,app.css,favicon.svg,secrets.js}`, строгий CSP без `unsafe-inline`; `/admin` → 303 на `/?page=state`.

| Маршрут | Результат |
|---|---|
| `GET /v3/ui/catalog` | `sections` из активных `ontology.type`: `key, title, type, description, count` |
| `GET /v3/ui/records?type=&q=` | `sections` и карточки (`items`) с поиском; неизвестный `type` — 404 |
| `GET /v3/ui/record/{id}` | `item` — разрешённая карточка активного типа; служебная/недоступная — 404 |

Карточки отдают человеческие поля и вложения `{id,title,bytes,order?,month?}`, без `sha256`, путей, `ontology_version` и сырого JSON. Активные типы читаются только из пространства `ontology`. Старый `POST /v3/ui/feed` сохранён для совместимости.

## Диагностика владельца

- `GET /v3/admin/summary` — без токена только для подсети из `private/monitor.network` (при прямом HTTPS, заголовки `X-WorldStore: admin`, `Sec-Fetch-Site: same-origin`). Без файла возвращает `{"enabled":false}`.
- `GET /v3/admin/status` — только владелец (`401` без токена, `403` обычному ключу): события (до 50), показатели API/БД/диска, `watchdog`, `integrity`, `growth`, `metrics_history` (до 720 точек), `records_by_kind` (до 200).
- `GET /v3/admin/storage` — подсчёт файлов и байтов по истории (один процесс одновременно; лимит 20 000 ссылок/файлов; 409 — занято, 503 — недоступно).
- Старые сессии `/v3/admin/session` (`POST/GET/DELETE`, cookie 12 ч, Secure/HttpOnly/SameSite=Strict) сохранены для совместимости; веб-клиент использует Bearer.

## Проверка

`WS_API_TEST=1 WS_INIT_SQL=0 python -m pytest -q tests/test_api.py` на отдельной синтетической БД. Остальные тесты — в [testing.md](testing.md).
