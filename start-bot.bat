@echo off
chcp 65001 >nul
setlocal EnableExtensions
title TableDeck Control Room
cd /d "%~dp0"

set "PORT=%TABLEDECK_PORT%"
if "%PORT%"=="" set "PORT=8787"

echo.
echo ========================================
echo   TableDeck - Booking Control Room
echo ========================================
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] .venv\Scripts\python.exe not found.
  echo         Please set up Python venv and dependencies first.
  pause
  exit /b 1
)

if not exist "web\dist\index.html" (
  call :build_ui
  if errorlevel 1 exit /b 1
)

:: Check if already running
".venv\Scripts\python.exe" -c "import socket,sys; s=socket.socket(); s.settimeout(0.5); rc=s.connect_ex(('127.0.0.1', %PORT%)); s.close(); sys.exit(0 if rc==0 else 1)" >nul 2>&1
if not errorlevel 1 (
  echo [OK]   TableDeck is already running at http://127.0.0.1:%PORT%
  echo [INFO] Opening browser...
  start "" "http://127.0.0.1:%PORT%"
  ping -n 3 127.0.0.1 >nul
  exit /b 0
)

echo [INFO] Opening browser once server is ready at http://127.0.0.1:%PORT% ...
start "" /b ".venv\Scripts\python.exe" -c "import socket,sys,time,webbrowser; h,p,u=sys.argv[1],int(sys.argv[2]),sys.argv[3]; exec('for _ in range(50):\n s=socket.socket(); s.settimeout(0.3)\n try:\n  if s.connect_ex((h,p))==0: webbrowser.open(u); break\n finally: s.close()\n time.sleep(0.3)')" 127.0.0.1 %PORT% "http://127.0.0.1:%PORT%"

echo [INFO] Starting TableDeck Server (close this window to stop)...
echo.
".venv\Scripts\python.exe" -u server.py
set "SRV_ERR=%ERRORLEVEL%"
if not "%SRV_ERR%"=="0" (
  echo.
  echo [ERROR] Server exited unexpectedly - exit code %SRV_ERR%.
  pause
)
exit /b %SRV_ERR%

:build_ui
echo [INFO] Building Web UI for the first time...
pushd web
if not exist "node_modules" (
  call npm install
  if errorlevel 1 goto :npm_install_failed
)
call npm run build
if errorlevel 1 goto :npm_build_failed
popd
exit /b 0

:npm_install_failed
set "BUILD_ERR=%ERRORLEVEL%"
popd
echo [ERROR] npm install failed - exit code %BUILD_ERR%.
pause
exit /b 1

:npm_build_failed
set "BUILD_ERR=%ERRORLEVEL%"
popd
echo [ERROR] Web UI build failed - exit code %BUILD_ERR%.
pause
exit /b 1
