@echo off
setlocal
cd /d "%~dp0" || goto failed
if not exist "app.py" (
  echo Place this file next to app.py in the TMH project folder.
  pause
  exit /b 1
)
set "TBH_HOST=127.0.0.1"
set "TBH_PORT=5051"
set "TBH_DATA_DIR=%~dp0data-cinematic"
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
".venv\Scripts\python.exe" -c "import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1); s.bind(('127.0.0.1',5051)); s.close()"
if errorlevel 1 (
  echo Cannot use port 5051. Check for another running server.
  pause
  exit /b 1
)
echo TorBox Media Hub - Cinematic Blue
echo Open http://127.0.0.1:5051 once Flask reports that the server is running.
echo This launcher uses the separate data-cinematic folder.
".venv\Scripts\python.exe" app.py
if errorlevel 1 goto failed
echo Server stopped.
pause
exit /b 0
:failed
echo Startup failed. Check Python 3.10+, the installation log and port 5051.
pause
exit /b 1
