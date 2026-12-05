@echo off
rem Double-click to run Leads Collector on Windows 10 or 11. It uses the Node.js on this computer when it is
rem recent enough, otherwise downloads one into .tools\node, then runs scripts\local.js. Keep the window open.
setlocal
cd /d "%~dp0"
title Leads Collector
set "NODE_VER=v24.11.1"
set "NODE_DIR=%~dp0.tools\node"
if exist "%NODE_DIR%\node.exe" goto portable
where node >nul 2>nul
if errorlevel 1 goto download
node -e "const [a,b]=process.versions.node.split('.').map(Number);process.exit(a>22||(a===22&&b>=12)||(a===20&&b>=19)?0:1)" >nul 2>nul
if errorlevel 1 goto download
node scripts\local.js
if errorlevel 1 goto failed
goto :eof

:download
set "ARCH=x64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "ARCH=arm64"
echo Downloading Node.js %NODE_VER% (first start only)...
if not exist ".tools" mkdir ".tools"
curl -fL --retry 3 -o ".tools\node.zip" "https://nodejs.org/dist/%NODE_VER%/node-%NODE_VER%-win-%ARCH%.zip"
if errorlevel 1 goto failed
tar -xf ".tools\node.zip" -C ".tools"
if errorlevel 1 goto failed
del ".tools\node.zip"
if exist "%NODE_DIR%" rmdir /s /q "%NODE_DIR%"
move ".tools\node-%NODE_VER%-win-%ARCH%" "%NODE_DIR%" >nul
if errorlevel 1 goto failed

:portable
set "PATH=%NODE_DIR%;%PATH%"
"%NODE_DIR%\node.exe" scripts\local.js
if errorlevel 1 goto failed
goto :eof

:failed
echo.
echo Leads Collector could not start. See the messages above.
pause
exit /b 1
