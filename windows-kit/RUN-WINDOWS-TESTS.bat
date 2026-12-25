@echo off
setlocal enableextensions
title deckd - Windows smoke test
cd /d "%~dp0"
echo.
echo  DECKD - Windows smoke test
echo  ==========================
echo  Running the automated test (runtime, config, sim, GUI/Qt, service,
echo  autostart, shortcuts, deckmon). Results go to WINDOWS-TEST-REPORT.txt.
echo.

if not exist "%~dp0python\python.exe" (
  echo [X] python\python.exe not found. Run this from the C:\deckd folder.
  pause
  exit /b 1
)

"%~dp0python\python.exe" "%~dp0windows_smoke_test.py"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo  [OK] All tests passed.
) else (
  echo  [!] Some tests failed ^(exit %RC%^). See WINDOWS-TEST-REPORT.txt
)
echo.
pause
exit /b %RC%
