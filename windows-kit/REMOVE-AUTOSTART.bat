@echo off
setlocal enableextensions
title deckd - remove autostart
echo.
echo  DECKD - remove autostart
echo  ------------------------
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall-autostart.ps1"
pause
