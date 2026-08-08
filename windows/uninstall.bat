@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo This removes containers but keeps configuration and alert files in the data folder.
set "COMPOSE_ARGS=-f docker-compose.yml"
if exist "windows\gpu.enabled" set "COMPOSE_ARGS=-f docker-compose.yml -f docker-compose.gpu.yml"
docker compose %COMPOSE_ARGS% down
pause
