# Наблюдатель на хосте

`infra/watchdog.py` проверяет HTTPS/health, PostgreSQL, API-контейнер, сертификат, диск, свежесть отчётов monitor и integrity. Запускается от оператора с доступом к Docker (Python 3.10+, OpenSSL, util-linux, cron). Он не видит остановку самого хоста или cron — для этого нужен внешний мониторинг.

## Cron

Пример для пользовательского crontab (пути, проект, IP и порт — свои):

```cron
PATH=/usr/local/bin:/usr/bin:/bin
* * * * * flock -n /srv/ws/monitor.lock python3 -B /opt/ws/infra/monitor.py ws-live /srv/ws
*/15 * * * * bash /opt/ws/infra/integrity.sh /srv/ws.env
* * * * * sleep 8; timeout 50s python3 -B /opt/ws/infra/watchdog.py ws-live /srv/ws --host 127.0.0.1 --port 18743 --recover
```

Через две минуты проверьте `private/watchdog.json`: свежий `timestamp`, `state=ok`, пустой `issues`. Если отчёт старше 180 секунд — проверьте cron, права и диск.

## Сигналы

- `disk_low/elevated/critical` — осталось ≤20/10/5% или ≤10/3 ГиБ (пороги `--warn-gib`, `--critical-gib`); `disk_unknown` — ошибка чтения.
- `metrics_stale` — нет свежего `monitor.json` (150 с); `growth_fast` — прогноз заполнения ≤30 дней; `growth_stale` — отчёт старше часа.
- `integrity_failed` / `integrity_stale` — ошибки или отсутствие свежего отчёта сверки.
- `cert_expiring` — до конца сертификата ≤14 дней; `cert_invalid` — неверный срок, IP или цепочка (листовой проверяется по `ca.crt`, иначе как самоподписанный).
- `health_failed`, `api_down`, `api_unhealthy`, `db_down` — проблемы API/БД.

## Восстановление и обслуживание

Флаг `--recover` перезапускает только API после трёх подтверждений зависания (`unhealthy` + таймаут/отказ HTTPS), не чаще 3 раз в час и не чаще раза в 10 минут. БД и остановленные сервисы не перезапускаются.

Перед обслуживанием: `flock .../watchdog.lock touch .../maintenance`, затем после проверки удалите флаг. В режиме обслуживания проверки идут, но перезапуски и уведомления заблокированы. Состояние попыток хранится в `watchdog-state.json`.

## Уведомления

> В текущей установке (решение владельца от 20.12.2026) внешние уведомления временно не используются: `--webhook-file` не задан, сигналы видны только в админке («Состояние») и `private/watchdog.json`. Внешний dead-man's switch не настроен.

Для внешних уведомлений укажите `--webhook-file` с HTTPS URL (файл 600 вне репозитория и состояния). При изменении набора проблем отправляется JSON `{timestamp,state,issues}`; ошибка доставки даёт `notify_failed`.

Проверка без Docker/сети: `python3 -B -m unittest discover -s tests -p test_watchdog.py`.
