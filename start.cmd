@echo off
rem Sets up arm-lab in this folder and opens it: see scripts\setup.ps1. On macOS and Linux: make start
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1" %*
exit /b %ERRORLEVEL%
