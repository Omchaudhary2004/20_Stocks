@echo off
setlocal EnableDelayedExpansion

echo ============================================================
echo   AmiBroker Data Flush ^& Token Setup
echo ============================================================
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
echo [INFO] Flushing stale AmiBroker data...
python test.py
if !ERRORLEVEL! NEQ 0 (
    echo.
    echo [ERROR] Data flush failed.
    pause
    exit /b !ERRORLEVEL!
)

echo.
echo [OK] All operations completed.
pause
