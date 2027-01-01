@echo off
setlocal
title Bilyon on an Android phone
cd /d "%~dp0mobile"
set "PATH=%PATH%;%LOCALAPPDATA%\Android\Sdk\platform-tools"

where npm >nul 2>nul
if errorlevel 1 (
  echo   Install Node.js 20 or newer first: https://nodejs.org
  goto end
)
where adb >nul 2>nul
if errorlevel 1 (
  echo   Install Android Studio first: https://developer.android.com/studio
  echo   Open it once so it can fetch the Android SDK, then run this file again.
  goto end
)
if not defined JAVA_HOME if exist "%ProgramFiles%\Android\Android Studio\jbr" set "JAVA_HOME=%ProgramFiles%\Android\Android Studio\jbr"
if not defined ANDROID_HOME set "ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk"

if /i "%~1"=="release" goto release

echo.
echo   1. Run start.bat first and leave it open.
echo   2. On the phone, turn on USB debugging in the developer options, and plug it in.
echo.
pause
if not exist node_modules call npm install
adb wait-for-device
adb reverse tcp:8000 tcp:8000
adb reverse tcp:8081 tcp:8081
call npx react-native run-android
goto end

:release
rem The release version, as its own app called "Bilyon test". It talks to the online test system, not to this computer
rem (server.production in mobile\app.json), so start.bat isn't needed.
echo.
echo   On the phone, turn on USB debugging in the developer options, and plug it in.
echo.
pause
if not exist node_modules call npm install
adb wait-for-device
rem only for this phone's kind of processor: a quarter of the work
set "ABI="
for /f "delims=" %%a in ('adb shell getprop ro.product.cpu.abi') do set "ABI=%%a"
if not defined ABI set "ABI=arm64-v8a"
cd android
call gradlew.bat installRelease -PtestSystem -PreactNativeArchitectures=%ABI%

:end
echo.
pause
