@echo off
REM Double-click: installs mcp into .venv and registers the YouTube uploader with the Claude desktop app.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_mcp.ps1"
pause
