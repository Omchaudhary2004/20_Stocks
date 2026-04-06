@echo off
setlocal EnableDelayedExpansion
:: ============================================================
::  run_nifty.bat
::  Launches BOTH data_collector.py AND data_pusher.py together.
::
::  CONFIGURATION: Edit the .env file in this folder.
::    ACCESS_TOKEN = <your Dhan token>
::    CLIENT_ID    = <your Dhan client ID>
::    AB_DB_PATH   = D:\AmiBroker\20_stocks   ← AmiBroker database path
::
::  Usage:
::    1. Edit .env with your settings (one time only).
::    2. Open AmiBroker and load your database.
::    3. Double-click this file.
::    4. Two terminal windows open — collector and pusher.
::    5. Close either window (or Ctrl+C) to stop that script.
:: ============================================================

echo ============================================================
echo   NIFTY Live Data System  ^|  Collector + Pusher Launcher
echo ============================================================
echo.
echo  All settings are loaded from .env in this folder.
echo  Edit .env to change Dhan token, Client ID, or AmiBroker path.
echo.
echo  PRE-FLIGHT CHECKLIST:
echo    [1] .env is configured  (ACCESS_TOKEN, CLIENT_ID, AB_DB_PATH)
echo    [2] AmiBroker is open with your database loaded
echo.
echo  Press any key to start, or close this window to abort.
pause > nul

echo.
set /p UPDATE_TOKEN="Do you want to update your Dhan API token? (Y/N, default is N): "
if /I "!UPDATE_TOKEN!"=="Y" (
    set /p NEW_TOKEN="Paste your new Dhan API Token: "
    if not "!NEW_TOKEN!"=="" (
        echo Updating .env with new token...
        python -c "import sys, re; s=sys.argv[1]; c=open('.env','r',encoding='utf-8').read(); c=re.sub(r'^ACCESS_TOKEN\s*=.*', 'ACCESS_TOKEN = ' + s, c, flags=re.MULTILINE); open('.env','w',encoding='utf-8').write(c)" "!NEW_TOKEN!"
        echo [OK] Token updated successfully.
    ) else (
        echo [INFO] No token provided. Skipping update.
    )
)

echo.
echo [INFO] Starting collector and pusher in separate windows...
echo.

:: ── Launch data_collector.py in its own window ────────────────────────────
start "NIFTY Collector  [Dhan API -> SQLite]" cmd /k ^
    "cd /d "%~dp0" && echo. && echo  [COLLECTOR] Starting... && echo. && python data_collector.py & echo. & echo [COLLECTOR STOPPED] & pause"

:: Small delay so collector can init DB before pusher starts reading it
timeout /t 4 /nobreak > nul

:: ── Launch data_pusher.py in its own window ───────────────────────────────
start "NIFTY Pusher  [SQLite -> AmiBroker]" cmd /k ^
    "cd /d "%~dp0" && echo. && echo  [PUSHER] Starting... && echo. && python data_pusher.py & echo. & echo [PUSHER STOPPED] & pause"

echo.
echo [OK]  Both scripts are running in separate windows.
echo.
echo  Collector window : live API ticks + bar flush log
echo  Pusher window    : AmiBroker push log
echo.
echo  To stop   : close the window or press Ctrl+C inside it.
echo  To export : run  export_nifty.bat
echo.
pause