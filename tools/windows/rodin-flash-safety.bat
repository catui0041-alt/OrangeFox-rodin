@echo off
setlocal
set "HERE=%~dp0"
if not exist "%HERE%rodin-flash-safety.ps1" (
  echo Missing rodin-flash-safety.ps1 next to this .bat file.
  pause
  exit /b 2
)
if "%~1"=="" (
  echo Drag an OrangeFox-rodin-*.img, a .zip, or a recovery log folder onto this file.
  echo You can also pass a path as the first argument.
  pause
  exit /b 2
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%rodin-flash-safety.ps1" "%~1"
set "RC=%ERRORLEVEL%"
echo.
echo Result code: %RC% (0=checks passed, 1=warning, 2=unsafe)
pause
exit /b %RC%
