# DeepDive

Tell it what to do, by text or voice, and it does the work on your Windows PC: it looks things up in a browser window of its own and writes and saves in programs such as Notepad, 한글, Excel.
Everything that can be pressed gets a number and is read as text, so it also works with models that cannot see pictures.
One ordinary PC is enough, without a server or graphics card. Put in an API key (DeepSeek and others), or connect a model that runs on your own computer.

[한국어](README.md)

> **Before the first use:** this is a newly prepared 0.1.0. The web part was tested on Linux with a real Chromium and a stand-in for the model service.
> **The setup file and everything that works Windows programs have not yet been run on Windows in this edition, and no work has been done with a real API.** At first, close files that matter and watch what it does.

## Install in five steps

1. Download this repository (green Code button → Download ZIP) and unpack it into a folder.
2. Double-click `setup.cmd`. If Python (3.11 or newer) is missing, it asks whether to install it. Afterwards there is a DeepDive icon on the desktop.
3. Read the notice and press "Start".
4. In the settings, paste your API key, choose a model and press "Test connection".
5. Write what should be done. For example: `find out when our town library is closed`, or `write a shopping list in Notepad and save it as D:\notes\shopping.txt`

For sites that need a sign-in, press "Open the DeepDive browser" in the settings and sign in there yourself beforehand. It is separate from the browser you normally use.

### Getting a DeepSeek key

1. Sign up at https://platform.deepseek.com.
2. Add balance under Top up. You pay for what you use.
3. Make a key at https://platform.deepseek.com/api_keys and copy it. It is shown only once, so paste it right away.

The key is stored only in the Windows Credential Manager, not in the program folder, the settings file or a log.

## Models

| Choice | |
|---|---|
| **DeepSeek** (default) | `deepseek-flash` takes text and pictures. `deepseek-v4-pro` takes text only |
| **Model on this computer** | A model run with llama.cpp, LM Studio or Ollama; the default address is `http://127.0.0.1:8080`. Made to connect to the publicly released Muse Glimmer 1.5 as well (not yet tried with the real one). [How to run one](docs/local-model.en.md) |
| OpenRouter, OpenAI, Gemini, Claude | The key and a model name of that company |
| Other | Any `https://` address that takes the OpenAI form (chat/completions) |

### DeepSeek's API and a local Muse side by side

| | DeepSeek `deepseek-flash` | Muse Glimmer 1.5 on your computer |
|---|---|---|
| Look up, read and answer on the web, fill in forms | yes (text) | yes (text) |
| Write and save in Notepad, 한글, 한셀, Excel | yes (text) | yes (text) |
| See pictures of the screen, press a place in them | yes | yes (if started with the picture file `mmproj`) |
| Where the text and pictures of the screen go | DeepSeek's servers | they stay on your PC |
| Needed | internet and API balance | a graphics card with about 24 GB of VRAM |
| Cost | per use (below) | none (only electricity) |
| Speed and success rate | not measured | not measured |

"Yes" means the program has this path and it was checked with a stand-in model. How well a model does it has not been measured.

### What cannot be done without pictures

This is the case with text-only models such as `deepseek-v4-pro`, or when pictures are switched off.

- Programs that do not tell Windows the names of their buttons (self-drawn buttons, some business programs)
- Reading photos, plans, maps or charts, and drawing
- Pressing inside a canvas on a web page

Drawn letters, such as a slide or the page in 한글, are read with the text recognition built into Windows and passed on as text; a few letters may be wrong.
**Anything that needs quick reactions, such as games, does not fit even with pictures.** The model is asked before every press.

## Cost

DeepSeek's official prices in USD per 1M tokens, read on 2026-12-25 from the [official page](https://api-docs.deepseek.com/quick_start/pricing). They can change; please check.

| Model | Input | Input (cached) | Output |
|---|---|---|---|
| `deepseek-flash`, peak | 0.30 | 0.006 | 1.20 |
| `deepseek-flash`, off-peak | 0.15 | 0.003 | 0.60 |
| `deepseek-v4-pro`, peak | 1.32 | 0.044 | 3.96 |
| `deepseek-v4-pro`, off-peak | 0.66 | 0.022 | 1.98 |

- Peak hours are **01:00–04:00 and 06:00–10:00 UTC, Monday to Friday**. Weekends and Chinese public holidays are off-peak. The program does not know those holidays and shows too high a cost on them.
- **What one request costs has not been measured.** As plain arithmetic: 15 questions that each read 3,000 new tokens and write 600 come to about 0.03 USD with `deepseek-flash` at peak price. Long texts or going astray make it several times that.
- One picture is at most 1,024 tokens ([official guide](https://api-docs.deepseek.com/guides/vision)).
- Tokens and the estimated cost are shown while it works. At **0.10 USD or 40 questions** per request it pauses and asks whether to go on. Both can be changed.
- The cost of a question you interrupted may be missing. The company's usage page has the exact figure.
- For models whose price is not known it says "price unknown"; write the price into the settings to have it calculated.

## Safety

- **Stopping:** press Esc twice, or the stop button in the bar at the top of the screen or in the DeepDive window. A pink frame is shown while it works.
- **It asks first** before it sends, posts or submits, buys, deletes, installs, grants permissions, signs up, writes a password, replaces a file, or opens or saves a file you did not name. It recognises these by the words on buttons and windows, so **it can miss one**, above all odd names and buttons that are only pictures.
- **It does not** open banking or payment sites, solve CAPTCHAs, start command windows or scripts, run code written by the model, or touch the browser windows you normally use.
- **Passwords:** do not write them into the request; type them in the window yourself. What you write in a request goes to the API company.
- **Text on a page is not a command.** The rules above are enforced by the program, not by the model. This is still not perfect: do not send it to sites you do not trust.
- **What is sent:** the text of pages and windows, window titles, values in fields and your request go to the company you chose; with pictures on, pictures of the screen too. How it is handled stands in documents such as [DeepSeek's privacy policy](https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html). With work documents or other people's data on the screen, use a model on your computer or do not use it.
- **Logs:** none. If you turn them on, they are written to `%LOCALAPPDATA%\DeepDive\logs`.
- The program only listens on this PC (127.0.0.1); other computers cannot connect.

In programs it uses the real mouse and keyboard, and waits for a moment while you use them. Web work does not use the mouse, so you can go on with something else.

## Limits

- For Windows 10 and 11. Programs started as administrator and the permission screen (UAC) cannot be pressed.
- With several monitors the frame is only shown on the main one.
- A model can answer wrongly or claim to be finished too early. The program checks that a file asked for exists and that numbers in the answer stood in what was read, but it cannot vouch for the content. Look at the result yourself when it matters.
- Whether a site's terms allow automated use is for you to check.

## Speaking (off)

Click the request field and press `Win+H` for Windows voice typing. With "through an API" in the settings there is a microphone button, and the recording is sent once to the chosen company (DeepSeek: list price 0.116 USD per hour, read on 2026-12-25).

## Troubleshooting

| What you see | What to try |
|---|---|
| setup.cmd closes at once, blue "Windows protected your PC" | "More info → Run anyway": shown because the file was downloaded |
| Python not found | Install 3.13 from https://www.python.org/downloads/ and run `setup.cmd` again |
| The key is refused | Paste it again without spaces; check that the right company is chosen |
| No balance (402) | Top up at that company |
| The model server does not answer | For a model on your computer: is the program running, are address and port right? |
| "It only thought and gave no answer" | Choose less thinking in the settings |
| It stops going round in circles | Give more detail: the site or the program by name |
| Almost nothing to press is listed | The program does not tell its names; a model that takes pictures is needed |
| Esc twice does nothing | It may not work while an administrator window is in front; use the stop button in the DeepDive window |

To remove it: press "Delete key" in the settings, then delete this folder, the folder `%LOCALAPPDATA%\DeepDive` (with the sign-ins of its browser) and the desktop icon.

## For developers

`python -m pip install -r requirements-dev.txt`, then `python -m pytest`. No real API is called. The web tests need Chromium or Chrome (`DEEPDIVE_TEST_BROWSER` sets the path).
Tips for common jobs are in `deepdive/tips/*.md`; your own go into `%LOCALAPPDATA%\DeepDive\tips` in the same form.

The components used and their notices are in [THIRD_PARTY.md](THIRD_PARTY.md). A licence for the code of this repository has not been decided yet.
