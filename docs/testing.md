# Локальные тесты

Нужны Python 3.12, PostgreSQL 16+ с `pg_trgm` (и `pgvector` для векторных тестов), UTF-8-локаль и Node.js 22+ для Web Crypto/MCP. Тесты запускайте в чистом окружении; никогда не используйте рабочую БД, сервер и реальные ключи.

## Полный прогон

`WS_QA_ADMIN` включает создание временных баз (ядро, миграция, timeline, приложение) и отдельной роли без SUPERUSER/BYPASSRLS. Укажите административное подключение к отдельному локальному PostgreSQL на `127.0.0.1`:

```bash
python -m pip install -r requirements.txt -c infra/constraints.txt
export WS_QA_ADMIN=postgresql://qa@127.0.0.1:58463/postgres
WS_QA_REQUIRE_VECTOR=1 python -m pytest -q -rs
```

PowerShell: `$env:WS_QA_ADMIN = '...'`. Отдельные наборы: `python -m pytest -q tests/test_acceptance.py`, `tests/test_core.py`, `tests/test_file_integrity.py`, `tests/test_watchdog.py`.

## Одноразовый PostgreSQL в WSL/Linux

```bash
export PATH="/usr/lib/postgresql/16/bin:$PATH"
qa=$(mktemp -d)
python -c 'import secrets; print(secrets.token_hex(32))' > "$qa/password"
initdb -D "$qa/data" -U qa --locale=C.UTF-8 -E UTF8 --auth=scram-sha-256 --pwfile="$qa/password"
printf '127.0.0.1:58463:*:qa:%s\n' "$(cat "$qa/password")" > "$qa/pgpass"; chmod 600 "$qa/pgpass"
PGPASSFILE="$qa/pgpass" pg_ctl -D "$qa/data" -l "$qa/log" -o "-h 127.0.0.1 -p 58463 -k $qa" -w start
export WS_QA_ADMIN=postgresql://qa@127.0.0.1:58463/postgres
python -m pytest -q -rs
PGPASSFILE="$qa/pgpass" pg_ctl -D "$qa/data" -m fast -w stop
```

В WSL `initdb` запускайте от непривилегированного пользователя. Без `WS_QA_ADMIN` интеграционные тесты пропускаются (`-rs` покажет список).

## Дополнительно

- **Векторный поиск:** `WS_QA_REQUIRE_VECTOR=1` — прогон остановится, если `ws_embeddings` не создана; проверьте `test_version_search`.
- **Мост журнала:** `WS_QA_JOURNAL_DIR` указывает на каталог с `worldstore_bridge.py` и `journal_server.py` (например, `..\Бортовой журнал\server`), затем `pytest tests/test_bridge_compat.py`.
- **Нагрузка:** `python -B -m pytest -q -s tests/performance.py::test_realistic` (4 потока с ограниченными ключами, файлы, версии, поиск). `WS_QA_SCALE=1` включает тест на 100 000 записей (`test_scale`), `test_selectivity` сравнивает планы поиска.
- **MCP/сейф:** `node --test client/mcp/mcp.test.mjs`, `node tests/test_vault.cjs`, `node --check client/desktop.cjs`.

## Docker-стенд

В [infra/README.md](../infra/README.md) описан тестовый проект `ws-test`: `infra/ws.sh "$envfile" test ...` поднимает одноразовый контейнер pytest с общим сетевым пространством БД и без доступа к ключам владельца. Профиль `test` включает Node.js.
