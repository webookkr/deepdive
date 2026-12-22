@echo off
chcp 65001 >nul
rem 딥다이브 원격 실행: 테일스케일 없이 아무 PC에서 집 서버 중계기에 붙는다. 마이크가 없으면 채팅창으로 지시.
rem 같은 폴더에 deepdive_key.txt (열쇠 한 줄)와 deepdive_server.txt (주소 한 줄, 예: wss://서버주소/deepdive/live) 를 둔다.
rem (예전 이름 qdive_key.txt / qdive_server.txt 도 읽음)
rem 처음 한 번: setup-deepdive-remote.cmd
cd /d "%~dp0"
set KEYF=deepdive_key.txt
if not exist %KEYF% set KEYF=qdive_key.txt
set SRVF=deepdive_server.txt
if not exist %SRVF% set SRVF=qdive_server.txt
if not exist %KEYF% (echo deepdive_key.txt 가 없습니다. 열쇠를 받아 한 줄로 저장하세요. & pause & exit /b 1)
if not exist %SRVF% (echo deepdive_server.txt 가 없습니다. 서버 주소를 한 줄로 저장하세요. & pause & exit /b 1)
set /p DEEPDIVE_KEY=<%KEYF%
set /p DEEPDIVE_RELAY=<%SRVF%
if not exist .venv\Scripts\python.exe (echo 먼저 setup-deepdive-remote.cmd 를 실행하세요. & pause & exit /b 1)
title 딥다이브 (원격)
.venv\Scripts\python.exe ptt.py --live %*
pause
