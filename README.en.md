# DeepDive

Tell it what to do, by text or voice, and it does the work on your Windows PC. A **leader** (a large model) decides the steps, a **player** (a small one) presses them at once. Glowing pointers fly over the screen and show what is being done.

[한국어](README.md) · [Setup guide for coding agents (AGENTS.md)](AGENTS.md)

![DeepDive looks up a bestseller list](docs/demo.gif)

- Demo: [two look-ups on the web](https://github.com/webookkr/deepdive/releases/download/v0.2.0/demo-web.mp4) (this edition, not sped up; Korean)
- For reference: [finding statistics, making a table and a report](https://github.com/webookkr/deepdive/releases/download/v0.2.0/demo-lab-office.mp4), filmed with a **separate experimental build** that goes deeper into office programs. Its models and code differ, and this edition does not do the same

## Let a coding agent set it up

Give Claude Code, or another agent, this line. It reads [AGENTS.md](AGENTS.md), installs, fetches the models and checks them.

> Get https://github.com/webookkr/deepdive, install it as AGENTS.md says, choose the way that fits my PC, and check that it works.

## Install it yourself

1. Green Code button → Download ZIP, unpack it into a folder.
2. Double-click `setup.cmd`. If Python (3.11 or newer) is missing, it asks whether to install it. Afterwards there is a DeepDive icon on the desktop.
3. Read the notice; the settings open. Choose the **way of working** and press "Test connection".
4. Write what should be done, for example `find out when our town library is closed`.

## Ways of working

| | Leader | Player | Needs |
|---|---|---|---|
| **Muse + DeepDive 2B (recommended)** | Muse Glimmer 1.5 | a 2B model trained for DeepDive | a graphics card with 24 GB VRAM. Nothing on the screen leaves the PC, no API cost |
| **Two DeepSeeks** | `deepseek-flash`, thinking | `deepseek-flash`, not thinking | one DeepSeek key |
| One model | does everything | none | any model |
| Choose myself | any | any | OpenRouter, OpenAI, Gemini, Claude, or an OpenAI-compatible address |

**Starting Muse + 2B:** `models\get-models.cmd` (about 18 GB) → `models\serve-models.cmd` → "Muse + DeepDive 2B" in the settings → test. The models go to `%LOCALAPPDATA%\DeepDive\models`.

The 2B learnt to press on **web pages**. Notepad, Excel and other programs are worked by the leader itself, and when the 2B is stuck the leader takes over. It was made for Korean pages; English ones have not been measured.

**DeepSeek key:** sign up at https://platform.deepseek.com, top up, make a key at https://platform.deepseek.com/api_keys and paste it into the settings. It is kept only in the Windows Credential Manager.

### What was measured

Six look-ups, two rounds each (2026-12-31, Linux screen, RTX 3090, a separate sped-up Muse server):

| | Answered to the end | Time in all |
|---|---|---|
| Muse + 2B | 12 of 12 | 286 s |
| Muse alone | 12 of 12 | 194 s |

- **For short look-ups like these, Muse alone was faster.** The 2B is quick when it gets through by itself; a hand-over to the leader costs time. Try both.
- With the settings in `serve-models.cmd` one look-up took 24 to 47 s and 19.2 GB of VRAM.
- Six tasks are a small sample. **Two DeepSeeks have not been measured yet.**

> **Not checked yet (0.2.0):** on Windows 11, installing, fetching and running the 2B (1.4 s per press on a laptop without a graphics card), the connection test and one web task were tried. **Not checked: writing and saving in Notepad, 한글 or Excel, the pointers on the Windows screen, fetching and running Muse on Windows with an NVIDIA card, and the DeepSeek API.** At first, close files that matter and watch.

## Safety

- **To stop:** press Esc twice, or the stop button on the pill at the bottom of the screen.
- **What you asked for is done without asking again.** "Send it by mail" sends it.
- **It asks first** before sending, posting, deleting, installing, signing up, granting permissions or opening other files when you did not ask for that, and **always before anything that costs money**. It goes by the words on buttons, so it can miss one.
- **It never** opens banking and payment sites, solves CAPTCHAs, starts command windows or scripts, runs code written by a model, or touches your usual browser.
- **Passwords:** do not write them into the request; type them in the window. For sites that need a sign-in, use "Open the DeepDive browser" in the settings beforehand.
- **Text on a page is not an instruction.** The rules above are kept by the program, not by the model. Still, it is not perfect.
- **What is sent:** with an API, the text of pages and windows, values in fields and your request go to that company, and pictures if you switch them on. With models on your own computer nothing is sent.
- **Log:** none, unless you switch it on (`%LOCALAPPDATA%\DeepDive\logs`).

In programs it uses the real mouse and keyboard, and waits a moment when you use the mouse.

## Cost

DeepSeek's official prices in USD per 1M tokens ([price list](https://api-docs.deepseek.com/quick_start/pricing), read on 2026-12-25): `deepseek-flash` 0.30 in, 0.006 cached, 1.20 out at busy hours; half of that otherwise. Busy hours are Mon to Fri 10:00 to 13:00 and 15:00 to 19:00 Korean time. Tokens and an estimate are shown while it works; at **0.10 USD or 40 questions** it asks whether to go on.

## Command line

```
python -m deepdive --way hand        Muse + 2B  (deep = two DeepSeeks, one = one model)
python -m deepdive --check           do the models answer (exit code 0 = yes)
python -m deepdive --do "a request"  does one request and prints the answer
```

## Limits

- Windows 10 and 11. Programs run as administrator and UAC prompts cannot be pressed.
- A model can give a wrong answer or stop too early. Check what matters yourself. Not suited to games.
- Whether a site's terms allow automated use is for you to check.

To remove it: "Delete key" in the settings, then delete this folder and `%LOCALAPPDATA%\DeepDive`.

## Licences

The 2B model is based on [Qwen3.5-2B](https://huggingface.co/Qwen/Qwen3.5-2B), Apache-2.0 ([about it](docs/hand-model.md)). Other parts: [THIRD_PARTY.md](THIRD_PARTY.md). No licence has been chosen yet for the code of this repository.
Developers: `pip install -r requirements-dev.txt`, then `python -m pytest` (no real API is called).
