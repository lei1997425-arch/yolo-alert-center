@echo off
chcp 65001 >nul
title YOLO Alert Center - Windows Installer
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
pause
