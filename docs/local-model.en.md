# Using a model on your own computer

With a model on your PC, the text and pictures of the screen do not leave it and there is no API cost. You need a graphics card with enough VRAM.
The easiest way is `models\get-models.cmd` and `models\serve-models.cmd` ([README](../README.en.md)). Below is how to do it by hand. **The llama.cpp way was tried with build b13849 on Linux with one RTX 3090. LM Studio and Ollama are taken from the official instructions and were not tried.**

In DeepDive's settings choose **Model on this computer**, write the address, then press "Load names" and "Test connection". If the test says "it sees pictures", pictures of the screen can be used. Only addresses on this PC (127.0.0.1) are accepted.

| Program | Address |
|---|---|
| llama.cpp (started as below) | `http://127.0.0.1:8080` |
| LM Studio | `http://127.0.0.1:1234` |
| Ollama | `http://127.0.0.1:11434` |

## Muse Glimmer 1.5 (Meta)

- **Official download:** https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF (no sign-up needed). Meta's own page https://dev.meta.ai/models/muse-glimmer links to this account.
- **Licence:** Apache 2.0, commercial use included. There is also a [usage policy](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B/blob/main/USAGE_POLICY.md) that rules out uses such as unlawful acts, impersonation and spam, and says the model is **not intended for people under 18**.
- **Size:** model 14.6 GiB + picture file (`mmproj`) 1.55 GiB, plus room for the context. Ollama's page says it runs on a single 24 GB graphics card or a Mac with 32 GB. With too little VRAM a part moves to RAM and it becomes much slower.
- Editions with similar names such as "Uncensored" or "Abliterated" are not from Meta.

### Way 1: LM Studio (easiest)

1. Install LM Studio from https://lmstudio.ai.
2. Find and download `meta/muse-glimmer-1.5` ([page](https://lmstudio.ai/models/muse-glimmer-1.5), 17.4 GB, takes pictures).
3. When loading it, set the context length to **32768** or more.
4. In the Developer tab switch on Start server. The address is `http://127.0.0.1:1234`.

### Way 2: Ollama

1. Install it from https://ollama.com.
2. In a command window: `ollama pull muse-glimmer-1.5` ([page](https://ollama.com/library/muse-glimmer-1.5), 19 GB, takes pictures).
3. Raise the context length to **32k** or more in the settings of the Ollama app. Below 24 GB of VRAM the default is 4k, far too short for DeepDive ([official note](https://docs.ollama.com/context-length)).
4. The address is `http://127.0.0.1:11434`, the model name `muse-glimmer-1.5`.

### Way 3: llama.cpp

1. Download the Windows build from https://github.com/ggml-org/llama.cpp/releases. For NVIDIA cards take a file with `win-cuda` in its name and the `cudart` file of the same number, and unpack both into one folder; for other cards `win-vulkan`.
   Picture input for this model was added on 2026-12-18, so the build must be newer than that.
2. Download two files from the official page above.
   - `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` (the model)
   - `mmproj-Muse-Glimmer-1.5-30B-INT4.gguf` (needed to see pictures)
3. Open a command window in that folder and start it.

```
llama-server -m Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf --mmproj mmproj-Muse-Glimmer-1.5-30B-INT4.gguf --image-max-tokens 2048 -c 32768 -np 1 -ngl 999 -fa on --temp 1.0 --top-p 0.95 --top-k 64 --host 127.0.0.1 --port 8080
```

- `-c` is the context length. Lower it if VRAM runs out, and set the same value in DeepDive's settings. Below 16384 long pages are hard to read.
- Do write `--port 8080`: newer builds have another default port.
- The helper model for more speed (`dflash-...gguf`) is left out here, because reports of crashes and broken text on Windows are still open ([1](https://github.com/ggml-org/llama.cpp/issues/35402), [2](https://github.com/ggml-org/llama.cpp/issues/35476)).

## Other models

Any model that takes pictures works the same way. In the lists of LM Studio and Ollama choose one marked Vision and set the context length to 32768 or more.
Smaller models are lighter but more often answer in the wrong form or go astray. Which ones do well has not been measured.
Text-only models work too; then only things that have a name can be pressed.
