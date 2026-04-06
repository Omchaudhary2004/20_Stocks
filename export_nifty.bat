@echo off
setlocal EnableDelayedExpansion
:: ============================================================
::  export_nifty.bat
::  Exports all stock tables from nifty_live.db to Excel.
::  One sheet per stock, timestamped filename, styled output.
::
::  Usage:
::    Double-click this file at any time — even while the
::    collector and pusher are running (SQLite handles concurrent reads).
:: ============================================================

echo ============================================================
echo   NIFTY DB Exporter  —  SQLite → Excel
echo ============================================================
echo.

:: DB is always in the same folder as this bat file (auto-path)
set DB_PATH=%~dp0nifty_live.db

:: Check the DB file actually exists
if not exist "%DB_PATH%" (
    echo [ERROR] Database not found at:
    echo         %DB_PATH%
    echo.
    echo  Make sure data_collector.py has been run at least once today.
    pause
    exit /b 1
)

:: Build a timestamped output filename in the same folder as this script
for /f "tokens=2 delims==" %%I in ('wmic os get localdatetime /value') do set DT=%%I
set TIMESTAMP=!DT:~0,8!_!DT:~8,6!
set OUT_FILE=%~dp0nifty_export_!TIMESTAMP!.xlsx

echo [INFO] Source DB : %DB_PATH%
echo [INFO] Output    : %OUT_FILE%
echo.

python "%~dp0export_to_excel.py" --db "%DB_PATH%" --out "%OUT_FILE%"

if %ERRORLEVEL% EQU 0 (
    echo.
    echo [SUCCESS] Export complete!
    echo [INFO]    File saved to: %OUT_FILE%
    echo.
    :: Ask user if they want to open it immediately
    set /p OPEN_NOW="Open the Excel file now? (y/n): "
    if /i "!OPEN_NOW!"=="y" start "" "%OUT_FILE%"
) else (
    echo.
    echo [ERROR] Export failed. Check the output above for details.
)

echo.
pause