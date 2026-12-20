# Таблицы и поиск

Запросы требуют `Authorization: Bearer <token>` и `Content-Type: application/json`. Для записи нужны права на `namespace`.

## Таблицы, строки, представления

`POST /v3/tables` создаёт таблицу (`ws.table`); ID глобально уникальны, без `/`:

```json
{"id":"sample","namespace":"demo","title":"Измерения","columns":[
  {"name":"series","type":"text","choices":["A","B"],"required":true},
  {"name":"mass","type":"number","unit":"kg","required":true},
  {"name":"previous","type":"ref","ref_kind":"ws.row"}
]}
```

Типы колонок: `text`, `number`, `integer`, `boolean`, `date` (YYYY-MM-DD), `datetime` (ISO 8601 с поясом → UTC), `ref` (ID доступной записи в том же пространстве, одна колонка `ref`). Колонок 1–256, неизвестные ключи запрещены, пропущенные необязательные → `null`. Схема неизменяема: для новых типов создайте таблицу и перенесите строки. Список схем — `GET /v3/records?kind=ws.table`, чтение — `GET /v3/tables/{id}`.

Строки (`ws.row`): `POST /v3/tables/{id}/rows`, тело `{"id":"sample-1","values":{...}}` (для правки `expected` = текущая версия и полный набор значений). Представления (`ws.view`): `POST /v3/tables/{id}/views`, тело `{"id":"by-mass","title":"По массе","query":{...}}`. История — `GET /v3/history/{id}`. Удаление — `POST /v3/commit` с `op:"delete"` (каскада нет; строки остаются доступны через API). При записи проверяются цели `ref`; строка хранит `source_id` таблицы и `target_id` цели.

## Запросы

`POST /v3/tables/{id}/query`, тело `{}` возвращает строки (`items`: `id, version, seq, title, values`):

```json
{
  "filters":[{"column":"mass","op":"gte","value":2}],
  "group_by":["series"],
  "aggregates":[{"op":"sum","column":"mass","alias":"total"},{"op":"avg","column":"mass","alias":"mean"}],
  "sort":[{"column":"total","desc":true}],
  "limit":50,"offset":0
}
```

Фильтры: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `contains` (без регистра), `is_null`; объединяются через И. Агрегаты: `sum`, `avg`, `min`, `max`, `count` (по строкам или заполненным значениям). `limit` по умолчанию 100, максимум 1000; пустые значения идут последними. Для представления: `POST /query` с `{"view_id":"by-mass","limit":10}`; менять можно только `limit` и `offset`.

## Поиск

`POST /v3/search` — `{"q":"измерение","mode":"hybrid","namespace":"demo","kind":"ws.table"}` (фильтры опциональны). Ответ: `items` с `id, version, namespace, kind, title, score` (по убыванию score, затем ID), пагинация `limit`/`offset`. Режимы:

- `fts` — русский и английский словари PostgreSQL (websearch-синтаксис);
- `trigram` — похожие фрагменты через `pg_trgm`;
- `vector` — косинусное сходство с вектором модели (точный перебор);
- `hybrid` — объединяет текстовые и (если передан `vector`) векторные кандидаты по максимуму оценки.

Текстовые GIN-индексы покрывают 4096 символов заголовка и по 65536 символов тела/data. Внешний вектор: `PUT /v3/search/vectors` с `{"id":"sample","version":1,"model":"example","vector":[1,0]}`; поиск — `{"mode":"vector","model":"example","vector":[1,0]}`. Допустимы 1–16000 координат; сервер не обращается к внешним моделям.

## Установка и проверка

Нужны `pg_trgm` и (опционально) `pgvector`: `ws/sql/03_search.sql` создаёт `ws_embeddings`; рабочей роли `ws` нужны права `SELECT, INSERT, UPDATE, DELETE` на неё. Без pgvector текстовый поиск работает, векторный возвращает 501. `infra/init.py` закрывает `public` для PUBLIC и выдаёт `EXECUTE` на `ws_text_candidates` роли `ws`. Пишите в `legacy`/`journal` через общий commit нельзя.

Тесты: `WS_QA_ADMIN=... python -m pytest -q tests/test_tables.py`, `tests/test_search_upgrade.py`.
