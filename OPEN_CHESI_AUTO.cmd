@echo off
setlocal
call "%~dp0OPEN_CHESI.cmd" --auto %*
set "chesi_result=%errorlevel%"
if "%~1"=="" pause
exit /b %chesi_result%
