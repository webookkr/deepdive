@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get-models.ps1" %*
if errorlevel 1 (echo. & echo It did not finish. The line above says why. Running it again goes on where it stopped.)
pause
