@echo off
setlocal
chcp 65001 <nul >nul
set "framework=%~dp0build\aios-framework"
if exist "%framework%\basic\bios\aios-framework.iso" set "framework=%framework%\basic"
if /i "%~1"=="--room-volume" set "framework=%~dp0build\aios-framework-room"
if /i "%~1"=="--room-volume" if exist "%framework%\durable\bios\aios-framework.iso" set "framework=%framework%\durable"
if not exist "%framework%\bios\aios-framework.iso" (
    echo Build the AIOS boot CD first. See tools\testkit\README.md.
    exit /b 1
)
where py.exe >nul 2>nul
if errorlevel 1 goto use_python
py -3 -B -X utf8 "%~dp0tools\testkit\framework-boot.py" --image "%framework%\image" --iso "%framework%\bios\aios-framework.iso" --interactive %*
exit /b %errorlevel%
:use_python
python -B -X utf8 "%~dp0tools\testkit\framework-boot.py" --image "%framework%\image" --iso "%framework%\bios\aios-framework.iso" --interactive %*
exit /b %errorlevel%
