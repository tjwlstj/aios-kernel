@echo off
setlocal
chcp 65001 >nul
where py.exe >nul 2>nul
if errorlevel 1 goto use_python
py -3 -X utf8 -B "%~dp0tools\hosted\open_chesi.py" %*
goto done
:use_python
python -X utf8 -B "%~dp0tools\hosted\open_chesi.py" %*
:done
set "chesi_result=%errorlevel%"
if not "%chesi_result%"=="0" if "%~1"=="" pause
exit /b %chesi_result%
