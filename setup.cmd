@echo off
setlocal
cd /d "%~dp0"
title DeepDive setup
set "DD=%LOCALAPPDATA%\DeepDive"
set "PY="
for %%V in (3.13 3.12 3.11 3.14) do if not defined PY (
  py -%%V -c "import tkinter" >nul 2>nul && set "PY=py -%%V"
)
if not defined PY (
  python -c "import sys,tkinter;sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo Python 3.11 or newer is needed and was not found.
  echo It can be installed now from python.org through winget ^(Windows' own installer^).
  choice /c YN /m "Install Python 3.13 now"
  if errorlevel 2 goto nopython
  winget install -e --id Python.Python.3.13 --scope user
  if errorlevel 1 goto nopython
  echo.
  echo Python is installed. Please run setup.cmd once more.
  pause
  exit /b 0
)
echo Using: %PY%
if not exist "%DD%" mkdir "%DD%"
%PY% -m venv "%DD%\venv" || goto failed
"%DD%\venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto failed
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\DeepDive.lnk');$s.TargetPath='%~dp0start.cmd';$s.WorkingDirectory='%~dp0';$s.WindowStyle=7;$s.Save()"
echo.
echo Done. DeepDive starts now; next time use the DeepDive icon on the desktop.
call "%~dp0start.cmd"
exit /b 0
:nopython
echo.
echo Please install Python 3.13 from https://www.python.org/downloads/ and run setup.cmd again.
pause
exit /b 1
:failed
echo.
echo Setup did not finish. The lines above say why ^(often: no internet connection^).
pause
exit /b 1
