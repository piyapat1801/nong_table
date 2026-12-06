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
  echo [INFO] Building Web UI for the first time...
  pushd web
  if not exist "node_modules" (
    call npm install
    if errorlevel 1 (
      set "BUILD_ERR=%ERRORLEVEL%"
      popd
      echo [ERROR] npm install failed (code %BUILD_ERR%).
      pause
      exit /b 1
    )
  )
  call npm run build
  set "BUILD_ERR=%ERRORLEVEL%"
  popd
  if not "%BUILD_ERR%"=="0" (
    echo [ERROR] Web UI build failed (code %BUILD_ERR%).
    pause
    exit /b 1
  )
)

:: Check if already running
".venv\Scripts\python.exe" -c "import socket,sys; s=socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1', %PORT%))==0 else 1)" >nul 2>&1
if not errorlevel 1 (
  echo [OK]   TableDeck is already running at http://127.0.0.1:%PORT%
  echo [INFO] Opening browser...
  start "" "http://127.0.0.1:%PORT%"
  timeout /t 2 /nobreak >nul
  exit /b 0
)

echo [INFO] Opening browser at http://127.0.0.1:%PORT% ...
start "" cmd /c "timeout /t 2 /nobreak >nul && start "" http://127.0.0.1:%PORT%"

echo [INFO] Starting TableDeck Server (close this window to stop)...
echo.
".venv\Scripts\python.exe" -u server.py
if errorlevel 1 (
  echo.
  echo [ERROR] Server exited unexpectedly.
  pause
)
