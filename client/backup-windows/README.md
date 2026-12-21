# WorldStore Backup для Windows

Приложение для ручного резервного копирования WorldStore 3 на ПК по локальной сети. Плановые инкрементальные копии делает `restic` на сервере ([operations.md](../../docs/operations.md#резервирование)); это приложение по-прежнему создаёт полный зашифрованный архив по кнопке. Запуск — ярлык **WorldStore Backup** на рабочем столе (или `WorldStoreBackup.exe` в `%LOCALAPPDATA%\WorldStore-Backup`).

## Настройка подключения

Перед первым запуском задайте переменные окружения `WS_BACKUP_HOST` (по умолчанию `127.0.0.1`), `WS_BACKUP_USER` (`worldstore`) и `WS_BACKUP_BASE` (абсолютный путь на сервере, по умолчанию `/srv/worldstore`). Сохранённые в приложении адрес и пользователь имеют приоритет.

## Что делает кнопка «Создать бэкап»

1. Подключается по SSH к серверу в локальной сети и проверяет ключ резервного копирования.
2. Запускает на сервере `infra/ws.sh live.env backup` (pg_dump + файлы + private + шифрование AES-256).
3. Расшифровывает архив на сервере, проверяет `SHA256SUMS` и `pg_restore -l`.
4. Скачивает `worldstore-<время>.tar.gz.gpg` на ПК в `Документы\WorldStore-Backups` (папку можно изменить).
5. Сверяет SHA-256 скачанного файла с серверным.
6. Удаляет временную копию на сервере.

Во время работы окно показывает этапы с отметками (подключение, подготовка архива, проверка на сервере, скачивание, SHA-256, очистка, готово), журнал событий с временем, таймер, проценты, скорость и оставшееся время скачивания.

## Доступы и ключ

- Пароль SSH при первом запуске вводится один раз и сохраняется под Windows DPAPI в `%LOCALAPPDATA%\WorldStore-Backup\ssh-password.dpapi`.
- Ключ расшифровки архива сохраняется под DPAPI в `%LOCALAPPDATA%\WorldStore-Backup\backup-key.dpapi` отдельно от архивов; при смене ключа на сервере старая копия сохраняется как `backup-key-*.dpapi.bak`.
- Внешние сети не используются: только SSH к серверу в локальной сети. Журнал ошибок — `%LOCALAPPDATA%\WorldStore-Backup\app.log`.

## Проверка без интерфейса

```powershell
python client\backup-windows\worldstore_backup.py --once
```

Сборка exe: `python -m PyInstaller --onefile --windowed --name WorldStoreBackup client/backup-windows/worldstore_backup.py`.

## Расшифровать ключ восстановления

Под той же учётной записью Windows:

```powershell
Add-Type -AssemblyName System.Security
$blob = [IO.File]::ReadAllBytes("$env:LOCALAPPDATA\WorldStore-Backup\backup-key.dpapi")
$key = [Security.Cryptography.ProtectedData]::Unprotect($blob, $null, 'CurrentUser')
[Text.Encoding]::UTF8.GetString($key)
```

Храните резервную копию ключа отдельно от архива. Восстановление архива — `infra/rollback.sh` на изолированном стенде ([docs/operations.md](../../docs/operations.md)).
