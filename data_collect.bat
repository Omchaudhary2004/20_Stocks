@echo off
setlocal EnableDelayedExpansion

:: ============================================================
::  run_collector_only.bat
::  Launches ONLY data_collector.py
::
::  CONFIGURATION: Edit the .env file in this folder.
::    ACCESS_TOKEN = <your Dhan token>
::    CLIENT_ID    = <your Dhan client ID>
::
::  Usage:
::    1. Edit .env (first time only)
::    2. Double click this file
:: ============================================================


echo ============================================================
echo      NIFTY Live Data System  ^|  Collector Only
echo ============================================================
echo.
echo  Reads API token from .env
echo.


:: ── Optional token update ───────────────────────────────
set /p UPDATE_TOKEN="Do you want to update Dhan API token? (Y/N, default N): "

if /I "!UPDATE_TOKEN!"=="Y" (

    echo.
    set /p NEW_TOKEN="Paste new ACCESS_TOKEN: "

    if not "!NEW_TOKEN!"=="" (

        echo Updating token in .env...

        python -c "import sys,re;c=open('.env','r',encoding='utf-8').read();c=re.sub(r'^ACCESS_TOKEN\s*=.*','ACCESS_TOKEN = '+sys.argv[1],c,flags=re.MULTILINE);open('.env','w',encoding='utf-8').write(c)" "!NEW_TOKEN!"

        echo.
        echo [OK] Token updated.
    )
)


echo.
echo ============================================================
echo   STARTING DATA COLLECTOR
echo ============================================================
echo.


:: ── run collector in new window ─────────────────────────
start "NIFTY Collector  [Dhan API -> SQLite]" cmd /k ^
"cd /d "%~dp0" && echo. && echo [COLLECTOR] Starting... && echo. && python data_collector.py & echo. & echo [COLLECTOR STOPPED] & pause"


echo.
echo Collector started in separate window.
echo.
echo Close that window or press CTRL+C to stop.
echo.

pause