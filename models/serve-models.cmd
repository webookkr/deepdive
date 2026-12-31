@echo off
rem Starts the two model servers for DeepDive, only for this computer (127.0.0.1).
rem   serve-models.cmd          leader (Muse, port 8080) and hand (2B, port 8081)
rem   serve-models.cmd hand     only the hand
setlocal
set "M=%LOCALAPPDATA%\DeepDive\models"
if not exist "%M%\llama\llama-server.exe" (echo Run get-models.cmd first. & pause & exit /b 1)
start "DeepDive hand 8081" /min "%M%\llama\llama-server.exe" -m "%M%\deepdive-hand-2b-q4_k_m.gguf" --alias deepdive-hand -c 10240 -np 1 -ngl 999 -fa on --jinja --reasoning off --host 127.0.0.1 --port 8081
if /i "%~1"=="hand" exit /b 0
start "DeepDive leader 8080" /min "%M%\llama\llama-server.exe" -m "%M%\Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf" --mmproj "%M%\mmproj-Muse-Glimmer-1.5-30B-INT4.gguf" --image-max-tokens 2048 --alias muse-glimmer-1.5 -c 32768 -np 1 -ngl 999 -fa on --jinja --host 127.0.0.1 --port 8080
echo Both servers are starting. The leader needs up to a minute. Close their windows to stop them.
