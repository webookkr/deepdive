@echo off
chcp 65001 >nul
rem 딥다이브 원격 PC 처음 설치: 파이썬 3.11+ 이 깔려 있어야 함 (python.org, 설치 때 "Add to PATH" 체크)
cd /d "%~dp0"
python -m venv .venv || (echo 파이썬을 찾지 못했습니다. python.org 에서 설치하세요. & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install numpy keyboard requests websocket-client pillow uiautomation
rem 마이크로도 말하려면 (없어도 채팅으로 됨):
.venv\Scripts\python.exe -m pip install sounddevice
echo.
echo 설치 끝. deepdive_key.txt 와 deepdive_server.txt 를 넣고 start-deepdive-remote.cmd 를 실행하세요.
pause
