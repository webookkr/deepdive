@echo off
setlocal
cd /d "%~dp0"
title DeepDive
set "VP=%LOCALAPPDATA%\DeepDive\venv\Scripts\python.exe"
if not exist "%VP%" (
  echo Please run setup.cmd first.
  pause
  exit /b 1
)
"%VP%" -X utf8 -m deepdive
if errorlevel 1 pause
