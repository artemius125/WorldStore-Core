@echo off
setlocal
cd /d "%~dp0"
where pythonw.exe >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw.exe "%~dp0worldstore_backup.py"
) else (
  python.exe "%~dp0worldstore_backup.py"
)
