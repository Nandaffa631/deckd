@echo off
setlocal enableextensions
title deckd - setup autostart
echo.
echo  DECKD - Windows setup
echo  ---------------------
echo  Adding autostart and the Start Menu shortcut, then starting deckd.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-autostart.ps1"
if errorlevel 1 (
  echo.
  echo [X] Setup failed. Try again from the same folder.
  pause
  exit /b 1
)

echo  Starting deckd now...
start "" /min wscript.exe "%~dp0deckd-launcher.vbs"
timeout /t 2 /nobreak >nul

echo.
echo  [OK] Done. deckd now starts when you log in to Windows.
echo       Open the GUI with the "deckd" shortcut in the Start Menu.
echo.
pause
