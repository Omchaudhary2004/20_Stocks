@echo off
setlocal EnableDelayedExpansion
:: ============================================================
::  run_simulated.bat
::  Launches SIMULATED collector AND pusher during off-market hours.
::
::  Runs:
::    - simulated_collector.py
::    - data_pusher.py --ignore-market-hours
::
::  This bypasses the 09:15-15:30 IST gate so you can test AmiBroker
::  at night or on weekends with random walk data.
:: ============================================================

echo ============================================================
echo   NIFTY SIMULATED Data System  ^|  Collector + Pusher Launcher
echo ============================================================
echo.
echo  This runs the offline random-walk simulator.
echo  It does NOT connect to Dhan. You can run this anytime!
echo.
echo  PRE-FLIGHT CHECKLIST:
echo    [1] .env is configured (AB_DB_PATH)
echo    [2] AmiBroker is open with your database loaded
echo.
echo  Press any key to start, or close this window to abort.
pause > nul


echo.
echo [INFO] Starting SIMULATOR and PUSHER in separate windows...
echo.

:: ── Launch simulated_collector.py in its own window ─────────────────────────
start "NIFTY SIMULATOR  [Local -> SQLite]" cmd /k ^
    "cd /d "%~dp0" && echo. && echo  [SIMULATOR] Starting... && echo. && python simulated_collector.py & echo. & echo [SIMULATOR STOPPED] & pause"

:: Small delay so collector can init DB before pusher starts reading it
timeout /t 4 /nobreak > nul

:: ── Launch data_pusher.py with flag in its own window ───────────────────────
start "NIFTY Pusher (Simulated Mode)  [SQLite -> AmiBroker]" cmd /k ^
    "cd /d "%~dp0" && echo. && echo  [PUSHER] Starting in simulation mode... && echo. && python data_pusher.py --ignore-market-hours & echo. & echo [PUSHER STOPPED] & pause"

echo.
echo [OK]  Both simulated scripts are running in separate windows.
echo.
echo  To stop   : close the window or press Ctrl+C inside it.
echo.
pause
