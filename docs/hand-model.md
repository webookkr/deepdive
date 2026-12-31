# deepdive-hand-2b

DeepDive's player: it reads one step and a numbered list of what is on a web page, and answers with the number to press. / 딥다이브의 플레이어: 할 일 한 줄과 화면의 번호 목록을 읽고 누를 번호를 답합니다.

- File: `deepdive-hand-2b-q4_k_m.gguf` (1.3 GB, GGUF, Q4_K_M), on the [release page](https://github.com/webookkr/deepdive/releases/tag/v0.2.0)
- Based on [Qwen/Qwen3.5-2B](https://huggingface.co/Qwen/Qwen3.5-2B) by the Qwen team, licence Apache-2.0. The weights were changed for this task. This model is under Apache-2.0 too.
- Needs about 1.7 GB of VRAM with a context of 10240.
- It knows one form of question only (see `HAND` in `deepdive/duo.py`), mostly with Korean pages. It is not a chat model and does not look at pictures.
- It learnt pressing on web pages, not Windows programs. It can press the wrong thing: DeepDive checks every press against its safety rules.
