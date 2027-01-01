@echo off
setlocal
title Bilyon
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
rem Started from PowerShell 7, as in many VS Code terminals, we get its list of modules. Windows' own PowerShell, used
rem below to fetch uv, can't load those and stops. Without a list it makes the right one itself.
set "PSModulePath="

where uv >nul 2>nul
if errorlevel 1 (
  echo.
  echo   The first time, this downloads "uv", a small free tool from astral.sh that fetches Python
  echo   and everything else Bilyon needs, about 150 MB. Nothing is changed outside your user folder.
  echo.
  pause
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
)
where uv >nul 2>nul
if errorlevel 1 (
  echo.
  echo   uv could not be installed. Check your internet connection and try again, or install it from
  echo   https://docs.astral.sh/uv/ and run this file once more.
  pause
  exit /b 1
)

rem A new version waiting next to this file goes in place first. The one you had is kept.
if not exist bilyon-update.zip goto run
uv run --no-project --python 3.12 python bilyon-update.zip
if not "%errorlevel%"=="0" goto stop
del bilyon-update.zip

:run
cd backend
uv run --no-project --python 3.12 --with-requirements requirements.lock --with "pixeltable-pgserver==0.7.2" python start.py %*

:stop
echo.
pause
