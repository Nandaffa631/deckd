@echo off
setlocal enableextensions
title deckd - setup autostart
echo.
echo  DECKD - Windows setup
echo  ---------------------
echo  Memasang autostart (Startup) + shortcut Start Menu, lalu menjalankan deckd.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-autostart.ps1"
if errorlevel 1 (
  echo.
  echo [X] Setup gagal. Coba jalankan lagi dari folder yang sama.
  pause
  exit /b 1
)

echo  Menjalankan deckd sekarang...
start "" /min wscript.exe "%~dp0deckd-launcher.vbs"
timeout /t 2 /nobreak >nul

echo.
echo  [OK] Selesai. Mulai sekarang deckd jalan otomatis saat login Windows.
echo       Buka GUI lewat shortcut "deckd" di Start Menu.
echo.
pause
