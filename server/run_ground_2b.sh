#!/bin/bash
# 클릭 위치 모델: UI-Venus-1.5-2B (BF16) on GPU1, :8102. 2026-12-18 측정 1280px 7/7, 0.08~0.28초, ~6GB.
# (8B FP8 은 7/7·0.17초·~12GB, 8B Q4 GGUF 는 7/7 이지만 Ollama 서버가 CPU 로 돌아 1.3초)
cd "${MODEL_DIR:-$HOME/models}"  # vLLM 가상환경(.venv)과 models/ 가 있는 폴더
export CUDA_VISIBLE_DEVICES=1
exec .venv/bin/vllm serve models/ground/UI-Venus-1.5-2B --served-model-name ground --trust-remote-code \
  --host 127.0.0.1 --port 8102 --gpu-memory-utilization ${GROUND_UTIL:-0.26} --max-model-len 4096 \
  --limit-mm-per-prompt '{"image":1,"video":0}' --max-num-seqs 2 --mm-processor-kwargs '{"max_pixels": 1048576}'
