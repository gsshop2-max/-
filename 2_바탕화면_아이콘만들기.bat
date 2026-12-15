@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File ".\make_shortcut.ps1"
if errorlevel 1 pause
