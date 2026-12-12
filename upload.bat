@echo off
REM Double-click to pick a video folder and upload it.
REM Or drag a video folder onto this file.
cd /d "%~dp0"
python youtube_upload.py %*
pause
