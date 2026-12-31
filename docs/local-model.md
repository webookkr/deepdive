# 내 컴퓨터의 모델로 쓰기

모델을 내 PC에서 돌리면 화면의 글과 그림이 밖으로 나가지 않고 API 요금도 없습니다. 대신 VRAM이 넉넉한 그래픽 카드가 필요합니다.
가장 쉬운 길은 `models\get-models.cmd` 와 `models\serve-models.cmd` 입니다([README](../README.md)). 아래는 직접 하는 방법입니다. **llama.cpp 방법(방법 3)은 b13849 판, Linux, RTX 3090 한 장에서 돌려 봤습니다. LM Studio와 Ollama는 공식 안내를 옮긴 것이고 돌려 보지 않았습니다.**

딥다이브 설정에서 **내 컴퓨터의 모델**을 고르고 주소를 적은 뒤 "이름 불러오기", "연결 시험"을 누르세요. 시험이 "그림을 봅니다"라고 하면 화면 그림도 쓸 수 있습니다. 이 PC의 주소(127.0.0.1)만 됩니다.

| 프로그램 | 주소 |
|---|---|
| llama.cpp (아래 명령대로 켰을 때) | `http://127.0.0.1:8080` |
| LM Studio | `http://127.0.0.1:1234` |
| Ollama | `http://127.0.0.1:11434` |

## Muse Glimmer 1.5 (Meta)

- **공식 내려받기:** https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF (가입 없이 받을 수 있음). Meta의 소개 쪽 https://dev.meta.ai/models/muse-glimmer 이 이 계정으로 연결됩니다.
- **라이선스:** Apache 2.0. 상업적으로도 쓸 수 있습니다. 별도의 [사용 정책](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B/blob/main/USAGE_POLICY.md)이 있어 불법 행위, 사칭, 스팸 같은 용도를 금하고, **만 18세 미만을 위한 것이 아니라고** 적혀 있습니다.
- **크기:** 모델 14.6GiB + 그림 파일(`mmproj`) 1.55GiB. 여기에 문맥 자리가 더 듭니다. Ollama의 소개에는 24GB 그래픽 카드 한 장 또는 메모리 32GB Mac에서 돈다고 적혀 있습니다. VRAM이 모자라면 일부가 RAM으로 가서 많이 느려집니다.
- 비슷한 이름의 "Uncensored", "Abliterated" 판은 Meta가 낸 것이 아닙니다.

### 방법 1: LM Studio (가장 쉬움)

1. https://lmstudio.ai 에서 LM Studio를 깝니다.
2. `meta/muse-glimmer-1.5`를 찾아 받습니다 ([소개](https://lmstudio.ai/models/muse-glimmer-1.5), 17.4GB, 그림 입력 됨).
3. 불러올 때 문맥 길이(Context Length)를 **32768** 이상으로 정합니다.
4. Developer 탭에서 Start server를 켭니다. 주소는 `http://127.0.0.1:1234`입니다.

### 방법 2: Ollama

1. https://ollama.com 에서 깝니다.
2. 명령 창에서 `ollama pull muse-glimmer-1.5` ([소개](https://ollama.com/library/muse-glimmer-1.5), 19GB, 그림 입력 됨).
3. Ollama 앱 설정에서 문맥 길이를 **32k** 이상으로 올립니다. VRAM 24GB 미만에서는 기본값이 4k라 딥다이브에는 너무 짧습니다([공식 안내](https://docs.ollama.com/context-length)).
4. 주소는 `http://127.0.0.1:11434`, 모델 이름은 `muse-glimmer-1.5`입니다.

### 방법 3: llama.cpp

1. https://github.com/ggml-org/llama.cpp/releases 에서 Windows용을 받습니다. NVIDIA 카드는 이름에 `win-cuda`가 든 것과 같은 번호의 `cudart` 파일을 받아 한 폴더에 풉니다. 다른 카드는 `win-vulkan`입니다.
   이 모델의 그림 입력은 2026-12-18에 들어갔으니 그 뒤에 나온 판이어야 합니다.
2. 위의 공식 쪽에서 두 파일을 받습니다.
   - `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` (모델)
   - `mmproj-Muse-Glimmer-1.5-30B-INT4.gguf` (그림을 보는 데 필요)
3. 그 폴더에서 명령 창을 열고 켭니다.

```
llama-server -m Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf --mmproj mmproj-Muse-Glimmer-1.5-30B-INT4.gguf --image-max-tokens 2048 -c 32768 -np 1 -ngl 999 -fa on --temp 1.0 --top-p 0.95 --top-k 64 --host 127.0.0.1 --port 8080
```

- `-c`는 문맥 길이입니다. VRAM이 모자라면 줄이고, 딥다이브 설정의 문맥 길이도 같은 값으로 맞추세요. 16384보다 작으면 긴 쪽을 읽기 어렵습니다.
- `--port 8080`을 꼭 적으세요. 새 판의 기본 포트는 다른 번호입니다.
- 더 빠르게 하는 보조 모델(`dflash-...gguf`)은 Windows에서 멈추거나 틀린 글이 나온다는 신고가 아직 열려 있어([1](https://github.com/ggml-org/llama.cpp/issues/35402), [2](https://github.com/ggml-org/llama.cpp/issues/35476)) 여기서는 뺐습니다.

## 다른 모델

그림을 받는 모델이면 같은 방법으로 됩니다. LM Studio와 Ollama의 목록에서 Vision 표시가 있는 것을 고르고, 문맥 길이를 32768 이상으로 두세요.
작은 모델일수록 가볍지만 정해진 꼴로 답하지 못하거나 헤매는 일이 많습니다. 어떤 모델이 잘하는지는 재지 않았습니다.
글만 받는 모델도 됩니다. 그때는 이름이 있는 것만 누를 수 있습니다.
