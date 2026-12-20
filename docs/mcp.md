# MCP-коннектор

Отдельный процесс Node.js 24: читает JSON-RPC из stdin, пишет в stdout, обращается к API v3 по HTTPS. Npm-пакеты не нужны. У каждого коннектора свой конфиг и свой ключ; ключ владельца не передаётся.

## Подключение

1. Создайте закрытый каталог вне репозитория: `0700`, файлы `0600` (на Windows ограничьте ACL).
2. Сохраните токен v3 в `reader.token` (одна строка). Ограничьте права ключа на сервере.
3. Положите рядом `reader.json`; для приватного CA укажите `"caFile": "ca.pem"`.

```json
{
  "url": "https://127.0.0.1:18743",
  "tokenFile": "reader.token",
  "profile": "reader",
  "caFile": "ca.pem",
  "tools": ["worldstore_me", "worldstore_search", "worldstore_read"]
}
```

4. Зарегистрируйте процесс в хосте:

```toml
[mcp_servers.worldstore_v3]
command = "node"
args = ["/opt/worldstore/client/mcp/index.mjs", "/home/user/.config/worldstore/reader.json"]
```

5. Вызовите `tools/list` и `worldstore_me`: проверьте `read`, `write`, `ids`. Токен перечитывается при каждом запросе; после правок JSON или CA перезапустите процесс.

Профиль `reader` только читает; для записи нужны `"profile":"writer"` и отдельный ключ. Без `tools` доступны все инструменты профиля, пустой список отключает все, неизвестное имя останавливает запуск. Сервер всё равно проверяет права. Локальный список не изолирует процесс от других программ пользователя.

## Инструменты

Префикс `worldstore_` опущен; полные схемы — в `tools/list`, ответ — JSON в `content[0].text`.

| Чтение | Назначение |
|---|---|
| `me`, `snapshot` | Права токена и текущий `seq` |
| `search` | `q` (`fts`/`trigram`), `model`+`vector`, `hybrid`; страницы через `offset` |
| `records`, `read` | Живые записи по ID или одна запись (включая `deleted`); для стабильности передавайте `at` |
| `history` | Версии ID по `seq`; `after` — последний полученный `seq` |
| `timeline` | Срез `at`/`known_at`, `event_from`/`event_until`, `valid_at`, фильтры, `after`, `limit` (по умолчанию 10) |
| `sync` | Изменения после `after` до `at`; лимит в коммитах, по умолчанию 2 |
| `links` | Страница связей по концу: `direction` (`in`/`out`/`both`), `namespace`, `kind` связи |
| `table`, `query` | Схема таблицы и запрос (`filters`, `sort`, `group_by`, `aggregates`, `limit`, `offset`, `view_id`) |
| `file_get` | Файл по ID в base64 и размере (историческая версия — с `at`) |

Для `links` закрепите `at` и передавайте `next_after` в `after` до `null` (даже при пустом списке). Для связей по одному концу используйте `timeline` с `source_id`/`target_id`.

| Writer | Назначение |
|---|---|
| `commit` | Атомарный пакет `ops` с ключом идемпотентности `key` |
| `vector` | Внешний вектор для `id`, `version`, `model` |
| `table_put`, `row_put`, `view_put` | Таблицы, строки, представления (`expected=0` при создании) |
| `file_put` | Загрузка base64: `id`, `namespace`, `expected`, `title`, `key` |

Пример `worldstore_commit`:

```json
{"key":"demo-link-001","ops":[{
  "id":"link-001","namespace":"demo","expected":0,"kind":"link",
  "source_id":"a","target_id":"b","data":{"relation":"related"}
}]}
```

`expected` обязателен: 0 — создание, иначе текущая `version`. `put` заменяет запись целиком; при конфликте перечитайте её. Повтор — с прежним `key`, изменённый пакет — с новым. Удаление — `op:"delete"`, `id`, `namespace`, `expected` (см. [api.md](api.md)).

## Ограничения и проверка

- Целые числа — в безопасном диапазоне JavaScript (±9007199254740991); клиент сохраняет точные числа в текстовом ответе.
- Только корневой HTTPS без логина/параметров/фрагмента; проверяется сертификат и имя сервера, редиректы не выполняются. Произвольные заголовки и локальные пути через инструменты недоступны; управление токенами исключено.
- 60 секунд на запрос; тело HTTPS до 8 МиБ в каждую сторону, входная строка MCP до 16 МиБ. Для больших файлов — HTTP API. Один коммит `sync` не делится.
- При ошибке проверяйте `isError`; при сетевом сбое результат записи может быть неизвестен — сначала прочитайте состояние, автоматических повторов нет.
- Тест: `node --test client/mcp/mcp.test.mjs` (нужен OpenSSL из PATH или Git for Windows; работает на loopback без рабочей БД).
