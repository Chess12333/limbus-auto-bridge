@echo off
cd /d "%~dp0"
python start_bridge.py
if errorlevel 1 pause
timeout /t 2 >nul
