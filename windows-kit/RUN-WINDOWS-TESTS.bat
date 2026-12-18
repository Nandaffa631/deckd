@echo off
setlocal enableextensions
title deckd - Windows smoke test
cd /d "%~dp0"
echo.
echo  DECKD - Windows smoke test
echo  ==========================
echo  Menjalankan test otomatis (runtime, config, sim, GUI/Qt, service,
echo  autostart, shortcut, deckmon). Hasil ditulis ke WINDOWS-TEST-REPORT.txt.
echo.

if not exist "%~dp0python\python.exe" (
  echo [X] python\python.exe tidak ditemukan. Jalankan dari folder C:\deckd.
  pause
  exit /b 1
)

"%~dp0python\python.exe" "%~dp0windows_smoke_test.py"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo  [OK] Semua test lulus.
) else (
  echo  [!] Ada test gagal ^(exit %RC%^). Lihat WINDOWS-TEST-REPORT.txt
)
echo.
pause
exit /b %RC%
