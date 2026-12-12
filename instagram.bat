@echo off
REM Double-click to connect your Instagram account (paste the token from the Meta App Dashboard).
REM Or drag a video folder onto this file to post it as a Reel.
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
if "%~1"=="" (
  %PY% instagram_upload.py --login
) else (
  %PY% instagram_upload.py %*
)
pause
