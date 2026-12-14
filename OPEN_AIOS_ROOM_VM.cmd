@echo off
setlocal
call "%~dp0OPEN_AIOS_VM.cmd" --room-volume "%~dp0build\aios-framework-room\my-room\room.raw" %*
exit /b %errorlevel%
