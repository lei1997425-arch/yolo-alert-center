@echo off
chcp 65001 >nul
cd /d "%~dp0.."
docker info >nul 2>nul
if errorlevel 1 (
  echo Docker Desktop is not running. Starting it now...
  start "" "C:\Program Files\Docker\Docker\Docker Desktop.exe"
  echo Wait until Docker Desktop shows Engine running, then press any key.
  pause >nul
)
docker info >nul 2>nul
if errorlevel 1 (
  echo Docker engine is still unavailable. Open Docker Desktop and wait for Engine running.
  pause
  exit /b 1
)
set "COMPOSE_ARGS=-f docker-compose.yml"
if exist "windows\gpu.enabled" set "COMPOSE_ARGS=-f docker-compose.yml -f docker-compose.gpu.yml"
docker compose %COMPOSE_ARGS% up -d
start "" http://127.0.0.1:8878
pause
