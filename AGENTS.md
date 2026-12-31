# For coding agents (Claude Code and others)

You are setting up DeepDive for the person you work for. It is a Windows 10/11 desktop program (Python). Work through this in order and check each step. Talk to them in their language.

## 1. Choose the way of working

| Way | Choose it when | Needs |
|---|---|---|
| `hand` (recommended) | `nvidia-smi` shows a card with 24 GB VRAM and about 20 GB are free | 20 GB of disk; nothing leaves the PC |
| `deep` | no such card | a DeepSeek key of theirs; the text on the screen goes to DeepSeek; it costs money |
| `one` | they want a single model of their own | any OpenAI-compatible, Claude or local model |

Check: `nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv`. Tell the person which way you chose and why.

## 2. Install

PowerShell, in the folder of this repository. (`setup.cmd` does the same but waits for a key press.)

```
$dd = "$env:LOCALAPPDATA\DeepDive"; mkdir $dd -Force | Out-Null
py -3 -m venv "$dd\venv"            # Python 3.11 or newer with tkinter; else: winget install -e --id Python.Python.3.13 --scope user
$py = "$dd\venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -m deepdive --help            # must print the options
```

## 3a. Way `hand`: Muse + 2B

```
powershell -ExecutionPolicy Bypass -File models\get-models.ps1      # about 18 GB; run it again to go on after a break
models\serve-models.cmd                                             # leader on 127.0.0.1:8080, hand on 127.0.0.1:8081
& $py -m deepdive --way hand
& $py -m deepdive --check                                           # "ok", exit code 0. The leader needs up to a minute to load
```

Other servers work too, if the hand is served under the name `deepdive-hand` with thinking off, and the leader has a context of 32768 or more. Addresses are in the settings file.

## 3b. Way `deep`: two DeepSeeks

`& $py -m deepdive --way deep`. The person puts the key in themselves: start DeepDive (`start.cmd`) → Settings → API key. Do not ask for the key in your chat and do not write it to a file. Then press "Test connection" there.

## 4. Before the first request

Show the person the "Safety" part of the README and let them agree in the window (or, when they have told you so, `& $py -m deepdive --accept`). Do not accept for them.

## 5. Try it

```
& $py -m deepdive --do "Find the opening hours of the National Library of Korea"
```

It prints each step and the answer; exit code 0 = done. Compare the answer with the site before you say that it works. The PC must be unlocked. A browser window opens and glowing pointers show what is being done. Esc twice stops it. For daily use: `start.cmd`, or the desktop icon made by `setup.cmd`.

## Where things are

- Settings: `%LOCALAPPDATA%\DeepDive\settings.json` (names and defaults: `DEFAULTS` in `deepdive/config.py`). Keys are never in there.
- `deepdive/duo.py` leader and hand · `loop.py` one model · `safety.py` what is asked or refused · `web_hand.py` browser · `win/app_hand.py` programs · `scene.py`, `glow.py`, `win/overlay.py` the pointers
- Own tips for sites or programs: `%LOCALAPPDATA%\DeepDive\tips\*.md`, in the form of `deepdive/tips/*.md`
- Tests: `pip install -r requirements-dev.txt`, `python -m pytest` (no real API is called)

## If something fails

| Seen | Do |
|---|---|
| `the model server does not answer` | is `serve-models.cmd` running; `curl http://127.0.0.1:8080/health` and `:8081/health` |
| `the player answered: ...` | port 8081 serves another model, or thinking is on (`--reasoning off`) |
| out of VRAM | smaller `-c` in `serve-models.cmd`, set `"context"` in the settings to the same; or way `deep` |
| the CUDA build does not start | `get-models.ps1 -Backend cuda-12.4` or `-Backend vulkan` after deleting the `llama` folder in `%LOCALAPPDATA%\DeepDive\models` |
| `DeepDive is already running` | close its window |

Not yet tried by the makers with 0.2.0: `get-models.ps1` on Windows with an NVIDIA card (without one it worked, with `-HandOnly`), Muse on Windows, DeepSeek, writing into Notepad/한글/Excel and the pointer overlay on Windows. If one of these fails, fix it for the person and tell them what you changed.
Do not weaken `safety.py` to get past a question, and do not open the program to the network: it is meant for this PC only.
