@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File ".\build_exe.ps1"
if errorlevel 1 pause
