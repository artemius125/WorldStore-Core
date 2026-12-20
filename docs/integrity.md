# Регулярная проверка истории и файлов

`infra/integrity.sh` сверяет историю версий и вложения с PostgreSQL и файлами. Запуск от владельца env-файла:

```bash
bash infra/integrity.sh "$envfile"
```

Cron-строка (раз в 15 минут; пути подставьте свои):

```cron
*/15 * * * * /bin/bash /srv/worldstore/infra/integrity.sh /srv/ws-config/server.env
```

Скрипт использует `flock`, отдельный контейнер с ограничением CPU/памяти и монтирует данные только для чтения. Результат атомарно пишется в `$WS_STATE_DIR/private/integrity.json`. Контрольная точка хранится в `$WS_STATE_DIR/integrity`.

## Поля отчёта

- `timestamp` — время последней проверки состояния, `started` — начало цикла, `last_complete` — конец последнего полного обхода.
- `complete=true` — обход завершён; для исправного результата нужны нули в `missing`, `corrupt`, `errors` и `db_errors`.
- `missing` — отсутствующий файл, `corrupt` — несовпадение SHA-256, `errors` — ошибки чтения и логические несоответствия истории.
- `current_bytes`, `history_bytes`, `unlinked_bytes` — объём текущих, исторических и несвязанных файлов.
- `last_failed` сохраняет сигнал об ошибке до завершения следующего обхода.

При ошибках проверьте доступность тома, PostgreSQL и восстановленную копию ([operations.md](operations.md)). Не удаляйте файлы по отчёту `unlinked`. После восстановления в новом каталоге начните сверку с нуля — старую контрольную точку не переносите.

Тест: `bash infra/ws.sh "$envfile" test tests/test_integrity.py` (отдельный стенд).
