@echo off
setlocal
cd /d "%~dp0" || goto failed
if not exist "app.py" (
  echo Place this file next to app.py in the TMH project folder.
  pause
  exit /b 1
)

set "TBH_HOST=127.0.0.1"
set "TBH_PORT=15051"
set "TBH_URL=http://127.0.0.1:15051"
set "TBH_DATA_DIR=%~dp0"
set "PYTHONUTF8=1"

if exist ".venv\Scripts\python.exe" goto deps
where py >nul 2>&1
if errorlevel 1 goto usepython
py -3 -m venv .venv
if errorlevel 1 goto failed
goto deps

:usepython
python -m venv .venv
if errorlevel 1 goto failed

:deps
".venv\Scripts\python.exe" -c "import flask,requests,bs4,websockets" >nul 2>&1
if not errorlevel 1 goto run
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

:run
".venv\Scripts\python.exe" -c "import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1); s.bind(('127.0.0.1',15051)); s.close()" >nul 2>&1
if errorlevel 1 (
  echo Port 15051 is already in use. Opening %TBH_URL% in your active browser...
  start "" "%TBH_URL%"
  pause
  exit /b 0
)

echo ============================================================
echo   TorBox Media Hub - Cinematic Blue (Desktop)
echo   URL      : %TBH_URL%
echo   Data dir : %TBH_DATA_DIR%
echo   Close this terminal or press Ctrl+C to stop the server.
echo ============================================================
echo.

REM Wait asynchronously for Flask /api/health, then pass URL to the active browser.
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "for ($i=0; $i -lt 60; $i++) { try { $r = Invoke-WebRequest -Uri '%TBH_URL%/api/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { Start-Process '%TBH_URL%'; break } } catch {}; Start-Sleep -Milliseconds 500 }"

".venv\Scripts\python.exe" app.py
if errorlevel 1 goto failed
echo.
echo Server stopped.
pause
exit /b 0

:failed
echo.
echo Startup failed. Check Python 3.10+, dependencies, and port 15051.
pause
exit /b 1
