# Перенос резервной копии WorldStore 2.0.1

Нужна завершённая автономная копия SQLite и соседний каталог `<имя копии>.files` (или `--files /путь/к/CAS`). Исходник — только для чтения; рядом не должно быть WAL. Python 3.12.

## Порядок

1. Подготовьте пустую PostgreSQL 16+ и новый закрытый `WS_FILES`. Остановите запись в целевую БД до конца проверки.
2. Задайте `WS_ADMIN_DATABASE_URL` (права инициализации и обхода RLS) только для импорта; для сервиса оставьте роль без обхода RLS. `WS_MAX_FILE_BYTES` должен вмещать крупнейшее вложение.
3. Выполните по порядку:

```bash
python -m ws.db
python -m ws.migrate /backup/snapshot.sqlite
python -m ws.migrate /backup/snapshot.sqlite --verify-only
```

Сверьте JSON-отчёты (`source`, `records`, `versions`, `commits`, `seq`, `files`, размеры и SHA-256). Повторный импорт в непустую БД запрещён; `--verify-only` строгий, выполняйте его до новых записей и переноса сейфа. При ошибке транзакция откатывается; уже опубликованные файлы могут остаться (при повторе сверяются). При сбое соединения во время фиксации сначала запустите сверку. Для возврата сохраняйте исходную копию и её CAS до приёмки.

## Представление

- `legacy`: ID, глобальный `seq` с пропусками, группы изменений, удаление и даты UTC; `version` с 1 по ID; `data` — представление history для v1; `metadata.legacy_raw`, `legacy_commit` (ключ повтора и digest) и `legacy_rowid` (порядок в пакете).
- Журнал: каждая строка `journal_data` → `journal.row` с ключом `journal.row.<sha256([area,kind,ident])>`; `external_ids.ident`/`data.ident`, `data.row`, `metadata.legacy_raw.payload`. Сохраняются все строки, включая корзину и служебные.
- `journal.head` (rev), `journal.review` (решения), `journal.derived` (история). После последнего v1 seq каждой строке назначается свой seq; ранние состояния, утраченные в SQLite, не восстановить.
- Для `archive/entries` `event_at` берётся из `row[2]`, если дата ISO 8601 с поясом; иначе пусто. Все строки журнала получают одно `created_at` времени импорта, поэтому `known_at` до импорта журнал не видит.

## Доступ и синхронизация

Владелец читает `GET /private/journal/review` и `/private/journal/derived` с `Authorization: Bearer <owner.token>`. Для полного архива: `GET /v3/records?namespace=journal&kind=journal.row&limit=1000` (страницы через `after`), история — `/v3/history/{id}`. Не выдавайте обычным клиентам `journal`/`*`.

Старый клиент: `Authorization: Journal <64 hex>`, ключ сверяется с `WS_JOURNAL_SHA256_FILE` (по умолчанию `$WS_PRIVATE_DIR/journal.sha256`). `/private/journal/{area}` (`archive`, `memory`, `review`, `derived`): GET поддерживает `If-None-Match`; POST принимает `rev` и `ops` из троек `[kind,ident,row]` (до 16 МиБ, лимит ядра 8 МиБ на операцию; review/derived — 4 МиБ). Устаревший `rev` → 409. `row=null` удаляет строку из синхронизации (в ядре остаётся отметка/история владельца). Для синхронизированных оригиналов журнала см. [journal-sources.md](journal-sources.md).

## Тесты

`python -m pytest -q tests/test_migrate.py tests/test_journal.py`; интеграционный тест требует `WS_MIGRATE_TEST_URL` на пустую одноразовую БД.
