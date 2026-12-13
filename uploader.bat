@echo off
REM Double-click for the menu. Or from a terminal:  uploader.bat <command> ...   (uploader.bat --help)
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m social_uploader %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
