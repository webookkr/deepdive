# Third-party components / 쓰는 부품

No third-party source code, font, picture or model is included in this repository.
The release holds one model, `deepdive-hand-2b-q4_k_m.gguf`: a changed version of [Qwen3.5-2B](https://huggingface.co/Qwen/Qwen3.5-2B) (Qwen team, Apache-2.0), also under Apache-2.0; the licence text is `LICENSE-hand-model.txt` beside it.
`models/get-models.ps1` downloads, only when you run it, [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT) and [Muse Glimmer 1.5](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF) (Meta, Apache-2.0, with a [usage policy](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B/blob/main/USAGE_POLICY.md)) from their official pages.
`setup.cmd` installs these packages from PyPI on the user's computer, under their own licences:

| Package | Licence | Used for |
|---|---|---|
| [httpx](https://github.com/encode/httpx) | BSD-3-Clause | talking to the model service |
| [websocket-client](https://github.com/websocket-client/websocket-client) | Apache-2.0 | talking to DeepDive's own browser window |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU | pictures of the screen |
| [olefile](https://github.com/decalage2/olefile) | BSD-2-Clause | reading .hwp files |
| [uiautomation](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows) | Apache-2.0 | names of buttons and fields in Windows programs |
| [comtypes](https://github.com/enthought/comtypes) | MIT | needed by uiautomation |
| pytest (developers only) | MIT | tests |

`deepdive/hwpread.py` was written from Hancom's published format description:
본 제품은 한글과컴퓨터의 한글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.

The program uses the Chrome or Edge browser, the text recognition of Windows and, if the user sets one up, a model server; none of them is included.
DeepSeek, Muse, OpenAI, Gemini, Claude, OpenRouter, Windows, Edge, Chrome, 한글, 한셀, 한쇼 and other names belong to their owners. This project is not connected with them.
