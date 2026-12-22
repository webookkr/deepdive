"""라이브 중계기 (워크스테이션에서 돈다) — 화면을 계속 보며 도구를 쓰는 에이전트.

집 PC 도우미(live.py)가 대상 앱 화면을 바뀔 때마다 계속 흘려보내고(초당 최대 4장),
말이 끝나면 그 소리를 보낸다. 중계기는 최근 화면 몇 장(짧은 영상, 마지막이 지금) + 말소리 +
지금까지 한 일·메모·도구 결과를 계획 모델에 넣고, 모델이 한 줄씩 내는 명령을 나오는 즉시 실행한다.

모델이 쓰는 도구 (SYSTEM 참고):
  화면  click <대상 설명> / double_click / type / key / scroll      -> click 은 UI-Venus 가 좌표로 바꿈
  읽기  ui [거르는 말]   PC 가 화면 요소(UI Automation) 목록을 돌려줌: 탭·버튼·목록 이름과 위치
  기억  note "..."       이 요청 동안 남는 메모 (스크롤하며 세기 등)
  코드  python ... end   PC 에서 파이썬 실행, 출력이 돌아옴 (파일·데이터·계산·창 다루기)
  열기  open <앱 또는 주소>
  요령  skill <이름>     skills/<이름>.md 를 읽음 / learn <이름> ... end  새 요령을 저장(다음부터 목록에 뜸)
  흐름  look / wait <초> / say "..." / done
코드로 특정 질문을 대신 처리하지 않는다. 세기·훑어보기·코드 짜기는 모델이 도구와 스킬로 한다.

계획 모델은 바꿔 끼울 수 있다(환경 변수):
  PLANNER_URL / PLANNER_MODEL  기본 Qwen3-Omni (127.0.0.1:8000, qwen3omni)
  HEAR=omni     모델이 소리를 직접 듣는다(Omni 계열만)
  HEAR=whisper  whisper-ko(:8095)로 먼저 받아쓰고 글자로 넘긴다(영상만 보는 모델이면 이쪽)
  GROUND_URL / GROUND_MODEL    위치 모델 (127.0.0.1:8102, ground)

실행: .venv/bin/python relay.py  (포트 8110, 127.0.0.1 에만. 밖으로는 tailscale serve :8447)
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect

PLANNER_URL = os.environ.get("PLANNER_URL", "http://127.0.0.1:8000/v1/chat/completions")
PLANNER_MODEL = os.environ.get("PLANNER_MODEL", "qwen3omni")
HEAR = os.environ.get("HEAR", "omni")  # omni | whisper | minicpm
# HEAR=minicpm: MiniCPM-o 4.5 (llama.cpp-omni, 전이중)가 PC 소리+화면을 1초 단위로 계속 받고,
# 사용자가 시키는 말이면 '요청: ...' 한 줄을 낸다(말이 끝나기 0.4초 전쯤). 그 글자로 계획 모델이 일한다.
MINICPM_URL = os.environ.get("MINICPM_URL", "ws://127.0.0.1:9060/backend")
EARS_RESET_S = float(os.environ.get("EARS_RESET_S", "180"))  # 문맥이 차지 않게 조용할 때 세션을 새로 엶
# EARS_ACT=0(기본): 귀(MiniCPM-o)는 듣기만 하고 지시는 PC 가 보낸 말 조각을 Whisper 로 받아쓴 글자로 한다.
# 실사용(2026-12-18 21:45): '플레이 눌러봐'→'요청: 하스스톤/전쟁', 중국어 답, 일하는 중엔 무응답 → 명령 기준으로 못 씀
EARS_ACT = os.environ.get("EARS_ACT", "0") == "1"
WHISPER_URL = os.environ.get("WHISPER_URL", "http://127.0.0.1:8095/v1/audio/transcriptions")
GROUND_URL = os.environ.get("GROUND_URL", "http://127.0.0.1:8102/v1/chat/completions")
GROUND_MODEL = os.environ.get("GROUND_MODEL", "ground")
GROUND_ZOOM = os.environ.get("GROUND_ZOOM", "1") == "1"
PORT = int(os.environ.get("RELAY_PORT", "8110"))
SKILLS = Path(os.environ.get("SKILLS_DIR", Path(__file__).with_name("skills")))

CLIP_FRAMES = int(os.environ.get("CLIP_FRAMES", "1"))  # 모델에 넣는 최근 화면 수 (Qwen3-Omni 서버 한도 4장)
# 1장: 화면 전체(1280px)를 3장씩 넣으면 한 걸음 생각이 그만큼 느려짐 (실사용 일 하나 55~63초, 2026-12-18). 움직임을 봐야 하면 CLIP_FRAMES=3
CLIP_SECONDS = 3.0  # 이보다 오래된 화면은 넣지 않음 (마지막 한 장은 항상)
MAX_ROUNDS = int(os.environ.get("MAX_ROUNDS", "20"))  # 다시 보기 최대 횟수 (훑어보기는 여러 번 필요)
MAX_SECONDS = float(os.environ.get("MAX_SECONDS", "45"))  # 실시간 지시용: 오래 끄는 일은 멈추고 말로 알림
# '게임 해봐', '전장 플레이' 같은 긴 일: 45초로 끊으면 한 판도 못 함 (실사용 2026-12-18)
CONTINUE_RE = re.compile(r"^(계속|이어서|마저|continue)\s*(해|하자|가자|진행|해서)?\s*(줘|봐|주세요|해|하자)?\s*[.!~]*$", re.I)
LONG_RE = re.compile(r"플레이|게임\s*(을\s*)?(해|하자|해봐|해줘)|한\s*판|계속\s*해")
LONG_ROUNDS = int(os.environ.get("LONG_ROUNDS", "300"))
LONG_SECONDS = float(os.environ.get("LONG_SECONDS", "900"))
MAX_TOKENS = int(os.environ.get("MAX_TOKENS", "600"))  # 코드 블록이 들어갈 수 있게
SETTLE_S = 0.2  # 동작 뒤 화면이 다시 그려질 최소 시간 (PC는 바뀌면 0.25초 안에 새 화면을 보냄)
CHANGE_WAIT_S = 0.8  # 동작 뒤 바뀐 화면을 기다리는 최대 시간
RESULT_CHARS = 2500  # 도구 결과 하나를 모델에 넣는 최대 글자 수
WATCH_EVERY_S = float(os.environ.get("WATCH_EVERY_S", "1.0"))  # 감시 조건 확인 간격(새 화면이 있을 때만)
PROACTIVE = os.environ.get("PROACTIVE", "1") == "1"  # 쉬는 동안 화면이 크게 바뀌면 스스로 알아챔
NOTICE_CHANGE = float(os.environ.get("NOTICE_CHANGE", "0.12"))  # 이만큼(화면 비율) 바뀌면 살펴봄
NOTICE_COOLDOWN_S = 12.0
NOISE_WORDS = {"아빠", "엄마", "아", "어", "음", "네", "응", "야", "와", "헐", "감사합니다", "고맙습니다", "시청해주셔서 감사합니다"}


HALLUCINATION_PARTS = ("자막제공", "영상제공", "광고를포함", "시청해주셔서", "구독과좋아요", "좋아요와구독", "MBC뉴스", "다음영상에서")


def looks_like_request(text: str) -> bool:
    """짧은 외침·잡음·받아쓰기 헛소리는 지시가 아님 (식구 목소리 '아빠!' 로 일이 끊겼음, 2026-12-18 실사용)."""
    core = re.sub(r"[^가-힣A-Za-z0-9]", "", text or "")
    if len(core) < 4:
        return False
    if any(p in core for p in HALLUCINATION_PARTS):  # Whisper 가 잡음·영상 소리에서 지어내는 자막 문구
        return False
    words = re.sub(r"[^가-힣A-Za-z0-9 ]", " ", text).split()
    return not all(w in NOISE_WORDS for w in words) and " ".join(words) not in NOISE_WORDS


STOP_RE = re.compile(r"^\s*(그만|멈춰|중지|스톱|취소)")

SYSTEM = """You are a computer agent on the user's Windows PC, working live in the app "{app}".
You see the app as a short clip of recent frames (oldest first; the LAST frame is the screen right now){how}.
You decide everything yourself: what to click, what to read, what to count, when to write code.

Reply ONLY with command lines, one per line:
{heard}click <target>          describe in English what to click and where (a vision model finds it)
double_click <target>
type "text"             type at the cursor (click the input first when needed)
key NAME                enter, tab, backspace, escape, up, down, left, right, home, end, pageup, pagedown, delete, space, ctrl+a, ctrl+c, ctrl+v, ctrl+t, ctrl+w, ctrl+l
scroll up|down|top|bottom
ui [filter words]       get the app's UI element list (name, type, position). Exact names and counts of tabs, buttons, list items, menus
note "text"             keep a note for the rest of this request (running counts, collected items, plan)
python                  run Python on the PC: the word python alone on its line, then the code lines, then a line with only: end
                        (print() what you need; you get the output. Use it for files, data, math, system info, anything code does better)
open <app or URL>       start an app (notepad, chrome, calc ...) or open a URL in the default browser
skill <name>            read a skill guide (listed below) before doing that kind of task
learn <name>            save a new skill guide for next time: learn <name> alone on its line, then the guide lines, then: end
watch <condition> => <request>   keep watching the screen even after this request; when the condition becomes true,
                        you get <request> as a new request. Condition in English (what will be visible), request in Korean.
                        Use it for "when X happens, do/tell Y". unwatch removes all watches.
mark <target>           draw a circle on the screen around something to show the user where it is ("어디 있어?")
clear                   remove the marks
confirm "짧은 한국어" <seconds>   show a pill "<text> · N초" with [취소] [지금]; it goes ahead when time runs out unless the user cancels.
                        You decide when this is worth it; if cancelled, stop.
wait <seconds>          wait for something to load
look                    stop here; you get the new screen and the results of ui/python/skill, then continue
say "짧은 한국어"         tell the user something (answers, results, problems)
done                    the request is complete

Requests about files, folders, programs or the PC itself are not about the app on screen: do them with python or open.
If the user says you did it wrong, or tells you how it should be done: FIRST save the lesson with learn app_{app_key}
(write the whole guide: keep the lines already in it, add the new lesson as one short line), THEN do it again the right way.
If the screen did not change after your action, the action did not work: try another way instead of looking again.
When the answer is already visible on screen (a message preview, a number, a title), just say it; do not click to open things.
Rules: do what was asked, completely; for questions, find the answer and say it. say is read aloud: one or two short Korean sentences, no lists or markdown. Never repeat steps listed as done.
After click/open/scroll that changes the screen, or after ui/python/skill, write look to see the result.
No explanations, no numbering, no markdown.

Skills you can read: {skills}"""
# 도구 호출 방식: Qwen4 처럼 도구 호출로 훈련된 모델은 한 줄 명령보다 정식 도구 목록이 훨씬 안정적(측정 2026-12-18)
TOOL_MODE = os.environ.get("TOOL_MODE", "native" if any(k in PLANNER_MODEL.lower() for k in ("qwen4", "muse")) else "lines")
# Muse 는 enable_thinking:false 를 무시하고 최대(xhigh)로 생각한다 → 늘 reasoning_effort 를 같이 보냄
PLANNER_EFFORT = os.environ.get("PLANNER_EFFORT", "low")


def _fn(name, desc, props=None, req=None):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props or {}, "required": list((props or {}).keys()) if req is None else req}}}


_S = {"type": "string"}
TOOLS = [
    _fn("click", "Click a UI element on the current screen. A vision model finds it from your description.",
        {"target": {"type": "string", "description": "what to click and where (English or Korean)"}}),
    _fn("double_click", "Double-click a UI element (opens chat rooms, files, etc.).", {"target": _S}),
    _fn("drag", "Press on one thing and drag it to another place, then release (buy/sell/play cards in games, move files, draw).",
        {"from_target": {"type": "string", "description": "what to grab, and where"},
         "to_target": {"type": "string", "description": "where to drop it"}}),
    _fn("click_element", "Click a UI element by its exact name from the ui list. Most reliable for tabs, menu items and buttons that ui listed.",
        {"name": _S, "double": {"type": "boolean"}}, ["name"]),
    _fn("type_text", "Type text at the cursor (click the input first when needed).", {"text": _S}),
    _fn("press_key", "Press a key or combo: enter, tab, escape, backspace, up, down, ctrl+a, ctrl+c, ctrl+v, ctrl+t, ctrl+w, ctrl+l ...", {"key": _S}),
    _fn("scroll", "Scroll the app.", {"direction": {"type": "string", "enum": ["up", "down", "top", "bottom"]}}),
    _fn("ui", "List the app's UI elements (type | exact name | position). Use it to count or find tabs, buttons, list items, menus exactly.",
        {"filter": {"type": "string", "description": "optional words to narrow, e.g. tab"}}, []),
    _fn("note", "Keep a note for the rest of this request (running counts, collected items).", {"text": _S}),
    _fn("python", "Run Python 3 on the user's Windows PC (full access, work folder D:\\freefall\\work). print() what you need; you get the output. "
        "Use it for files, folders, data, math, system info, anything code does better than clicking.", {"code": _S}),
    _fn("open", "Start an app (notepad, chrome, calc ...) or open a URL.", {"what": _S}),
    _fn("skill", "Read a saved skill guide before that kind of task.", {"name": _S}),
    _fn("learn", "Save or rewrite a skill guide for next time (whole guide text).", {"name": _S, "guide": _S}),
    _fn("watch", "Keep watching the screen after this request; when the condition becomes visible, run the request by itself.",
        {"condition": {"type": "string", "description": "what will be visible, in English"}, "request": {"type": "string", "description": "what to do then, in Korean"}}),
    _fn("unwatch", "Remove all watches."),
    _fn("mark", "Draw a circle on the screen around something to show the user where it is.", {"target": _S}),
    _fn("clear_marks", "Remove the marks."),
    _fn("confirm", "Ask the user with a pill '<text> · N초' [취소] [지금]; no answer means cancel.", {"text": _S, "seconds": {"type": "integer"}}),
    _fn("wait", "Wait for something to load.", {"seconds": {"type": "number"}}),
    _fn("say", "Tell the user something, read aloud: one or two short Korean sentences.", {"text": _S}),
    _fn("look", "Stop here and look at the new screen and tool results before continuing. frames: how many recent frames to see "
        "(1 = just now; 2-4 to watch something change or animate, e.g. a game shop refreshing).",
        {"frames": {"type": "integer"}}, []),
    _fn("done", "The request is complete."),
]

SYSTEM_NATIVE = """You are 딥다이브, a computer agent on the user's Windows PC. The app in front is "{app}".
You see the WHOLE monitor (all windows, the desktop and the taskbar), not one app, as a short clip of recent frames
(oldest first; the LAST frame is the screen right now). The red ring with an arrow is the user's mouse pointer:
"here", "this", "where my mouse is" mean the thing under the red ring. Taskbar icons start apps. You decide everything yourself
and act only through the tools. SPEED MATTERS: the user is talking to you live. Put every step you can already see into ONE turn
(e.g. click the search box, type the text, key enter, done) instead of one tool per turn; call look only when the next step
depends on something that has not appeared yet.
Requests about files, folders, programs or the PC itself are not about the app on screen: use python or open.
To count or find browser tabs, buttons or list items exactly, call ui; do not count from the picture.
To open or start something: if it is visible on screen or in the taskbar, click it (or its window) first; search with python only
when it is nowhere on screen.
USE THE MOUSE LIKE A PERSON: apps and games (Battle.net, Hearthstone, menus, buttons, cards) are driven with click, drag, key and
scroll on what you see. NEVER use python to find, start or control an app or game (no file searches for .exe, no tasklist, no window
code); python is only for questions about files, folders or data, or when the user asks for code.
NARRATE: the user wants to hear what you do. Before each click, drag or typing, call say with a few Korean words about it
(e.g. say "전장 버튼 누를게요" then click, say "이 하수인 살게요" then drag), in the same turn as the action. When several windows match a name, pick the real app, not a browser tab about it.
If the request is unclear or looks misheard (odd words, no clear action), ask in one short sentence with say instead of guessing.
When the answer is already visible on screen, just say it. For questions, find the answer and say it, then done.
If the user says you did it wrong or how it should be done: FIRST learn app_{app_key} (keep the guide's old lines, add the lesson), THEN do it again.
If the user asks you to remember something (a fact, a name for a place on screen, a preference), save it with learn memory
(keep the old lines of your memory, add one short line; describe screen places in words, e.g. "Battle.net = the blue icon 3rd from the left
in the taskbar") and say a short confirmation. If asked whether you can remember, say yes in one sentence.
Always tell the user with say when you did nothing visible (no click, typing or opening).
If the screen did not change after your action, the action did not work: try another way.
LOGINS: when the user's request itself gives the id and password (or PIN), type them into the fields and press the login button,
then verify the result (logged-in page, name shown). Never say the password out loud: write **** instead of it in say lines.
If the page shows an error after submitting (e.g. a red line "아이디 또는 비밀번호가 틀렸어요"), read it and report it with say;
after 2 failed submits with the same values, stop retrying: report the error (or handoff to the user).
A password, certificate (공인인증서) PIN or OTP that is NOT in the request: go to the field, click into it, then write
handoff "비밀번호는 직접 입력해 주세요. 다 되면 '계속'이라고 써 주세요." and wait; after the user continues, check the result.
Never solve a CAPTCHA: hand it off the same way.
NAMES OVER PIXELS: when ui shows the names of buttons and fields, use click_ui <name> instead of clicking by position.
For a dropdown: click_ui the field, then click_ui the option's name (options in an open list are exposed by name), then check with ui.
VERIFY BY RESULT, NOT BY CLAIM: after any step that should change something (an object created, a file saved, a value typed,
a window opened), confirm the change from evidence: ui <name> showing the new element or value, the screen, or python checking the file.
When you report, say what you observed (e.g. "바디 5개 보임"), not what you intended.
BLOCKERS FIRST: before each next step, check whether a dialog, popup, toast or overlay covers what you need. If so, read its text and
clear it first the safe way: key escape, key enter on a one-button box, or 취소 / 닫기 / 나중에 / x. Never choose an option that loses
work (저장 안 함, 버리기, 삭제, Discard, Don't save); if only such options exist, say so and stop for a decision.
When your tool calls fully do what was asked (clicked the asked item, typed the asked text, answered), call done right after
them in the same turn. Call look only when your next step depends on what will appear. Never repeat a step that already worked.
When the request is complete, call done.
Skills you can read: {skills}"""


def tool_to_cmd(name: str, a: dict) -> str:
    q = lambda v: '"' + str(v).replace('"', "'") + '"'  # noqa: E731
    return {
        "click": lambda: f"click {a.get('target', '')}",
        "double_click": lambda: f"double_click {a.get('target', '')}",
        "drag": lambda: f"drag {a.get('from_target', '')} => {a.get('to_target', '')}",
        "click_element": lambda: f"click_ui{'2' if a.get('double') else ''} {a.get('name', '')}",
        "type_text": lambda: f"type {q(a.get('text', ''))}",
        "press_key": lambda: f"key {a.get('key', '')}",
        "scroll": lambda: f"scroll {a.get('direction', 'down')}",
        "ui": lambda: f"ui {a.get('filter', '')}".strip(),
        "note": lambda: f"note {q(a.get('text', ''))}",
        "python": lambda: "python\n" + str(a.get("code", "")),
        "open": lambda: f"open {a.get('what', '')}",
        "skill": lambda: f"skill {a.get('name', '')}",
        "learn": lambda: f"learn {a.get('name', '')}\n{a.get('guide', '')}",
        "watch": lambda: f"watch {a.get('condition', '')} => {a.get('request', '')}",
        "unwatch": lambda: "unwatch",
        "mark": lambda: f"mark {a.get('target', '')}",
        "clear_marks": lambda: "clear",
        "confirm": lambda: f"confirm {q(a.get('text', ''))} {int(a.get('seconds') or 10)}",
        "wait": lambda: f"wait {a.get('seconds', 1)}",
        "say": lambda: f"say {q(a.get('text', ''))}",
        "look": lambda: f"look {int(a.get('frames') or 1)}",
        "done": lambda: "done",
    }.get(name, lambda: "")()


async def plan_native(content: list, system: str):
    """도구 호출로 계획. 행동만 하고 끝을 안 정했으면 결과를 보고 이어가게 look 을 붙인다."""
    r = await http.post(PLANNER_URL, json={
        "model": PLANNER_MODEL, "temperature": 0, "max_tokens": MAX_TOKENS, "tools": TOOLS,
        "chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": PLANNER_EFFORT,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]})
    if r.status_code != 200:
        raise RuntimeError(f"planner {r.status_code}: {r.text[:300]}")
    msg = r.json()["choices"][0]["message"]
    calls = msg.get("tool_calls") or []
    cmds = []
    for c in calls:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except ValueError:
            args = {}
        cmd = tool_to_cmd(c["function"]["name"], args if isinstance(args, dict) else {})
        if cmd:
            cmds.append(cmd)
    text = (msg.get("content") or "").strip()
    if not cmds and text:
        cmds = [f'say "{text[:200]}"', "done"]
    heads = [x.split()[0] for x in cmds if x.strip()]
    if cmds and not any(h in ("look", "done") for h in heads):
        cmds.append("done" if all(h in ("say", "note", "watch", "unwatch", "mark", "clear") for h in heads) else "look")
    for cmd in cmds:
        yield cmd


HEARD_LINE = "heard: <what the user said, in Korean>   (first line, exactly once)\n"
BLOCK_CMDS = ("python", "learn")
PC_CMDS = ("ui", "python", "open", "click_ui", "click_ui2", "see", "focus", "set_ui")  # PC 에서 실행되고 결과가 돌아오는 것

app = FastAPI()
http = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0), limits=httpx.Limits(max_connections=20))


@dataclass
class Frame:
    seq: int
    ts: float
    jpeg_b64: str
    w: int
    h: int


@dataclass
class Session:
    ws: WebSocket
    frames: list[Frame] = field(default_factory=list)
    seq: int = 0
    app: str = ""
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    did: dict[str, asyncio.Future] = field(default_factory=dict)
    new_frame: asyncio.Event = field(default_factory=asyncio.Event)
    history: list[dict] = field(default_factory=list)  # 최근 끝난 지시: 무엇을 했고 뭐라고 답했나 (지적받으면 고치려고)
    watches: list[dict] = field(default_factory=list)  # {cond, then}: 말 없이도 화면을 보며 기다리는 조건
    busy: bool = False
    warm_task: object = None  # 미리 읽기(화면·입력 중 글) 요청
    typing: str = ""
    spec: dict = field(default_factory=dict)  # 미리 생각: {"partial","guess","lines","ready"}
    spec_task: object = None
    pin: object = None
    warm_after: bool = False
    director: object = None  # 감독 모드 task
    dir_streaming: bool = False  # 감독이 지시를 쓰는 중(마디별 먼저 실행 중이면 딥다이브는 끝내지 말고 다음 마디를 기다림)
    goal: str = ""  # 감독 중인 목표
    handoff_ev: object = None  # 사람 차례(비밀번호·PIN·OTP·캡차) 기다리는 중이면 Event
    dsteps: list = field(default_factory=list)  # 감독 단계표(완료 조건·증거)
    dir_facts: str = ""  # 감독 중 파이썬으로 계산한 결과(벽 목록 등) — 감독·플레이어에게 늘 붙임 (딥다이브 지시에 맥락·스킬 고르기용)
    live_notes: list = field(default_factory=list)
    big_plans: set = field(default_factory=set)  # 이번 목표에서 본 큰 도면 그림 / 도면 위에 겹쳐 본 그림
    overlays: set = field(default_factory=set)
    overlay_told: int = 0
    act_log: list = field(default_factory=list)
    ui_names: list = field(default_factory=list)  # 최근 ui 결과의 요소 이름(좌표 클릭을 이름 클릭으로 바꿀 때)  # 학습 기록: 보낸 동작(act id) 목록
    exec_t: float = 0.0  # 마지막으로 PC 동작을 보낸/끝낸 때 (손 보조가 끼어들 틈 판단)
    hand_log: list = field(default_factory=list)  # 감독이 작동 중에 끼어든 말(딥다이브가 다음 줄부터 반영)
    dnotes: list = field(default_factory=list)  # 감독 중 사용자가 끼어든 말
    see_images: list = field(default_factory=list)
    last_see: str = ""  # 감독용: 마지막으로 본 그림 파일(딥다이브 쪽에서 비워도 남김)  # see 로 읽은 그림 파일(다음 차례에 넣음)
    chat: bool = False  # 이 PC 가 compose 를 보냄 → 화면 미리 읽기는 compose 때만(아무 때나 읽으면 캐시를 밀어냄)  # 입력 시작 때의 화면(입력 중 바뀌는 커서 때문에 캐시가 안 맞는 것 방지)
    wk: asyncio.Task | None = None  # 지시를 하나씩 처리하는 일꾼
    abuf: bytearray = field(default_factory=bytearray)  # 늘 듣기: 아직 귀에 안 넣은 소리 (16kHz int16)
    current: dict = field(default_factory=dict)  # 지금 하는 일 {req, steps}
    interrupted: dict = field(default_factory=dict)  # 끼어들어 멈춘 일 (다음 요청에 한 번 알려 줌)
    last_notice: tuple = (0.0, "")
    change: float = 0.0  # 마지막 화면이 앞 화면보다 바뀐 비율 (PC 가 잼)

    async def send(self, **msg):
        try:
            await self.ws.send_text(json.dumps(msg, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass

    def newest(self) -> Frame | None:
        return self.frames[-1] if self.frames else None

    def clip(self) -> list[Frame]:
        if not self.frames:
            return []
        now = self.frames[-1].ts
        recent = [f for f in self.frames if now - f.ts <= CLIP_SECONDS]
        return recent[-CLIP_FRAMES:]


LOG_SECRETS: list = []  # 지금 목표에 든 비밀번호 (로그에 **** 로)


def log(*a):
    txt = " ".join(str(x) for x in a)
    for sec in LOG_SECRETS + secrets_in(txt):
        txt = txt.replace(sec, "****")
    print(time.strftime("%H:%M:%S"), txt, flush=True)


def skill_index() -> str:
    SKILLS.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(SKILLS.glob("*.md")):
        first = next((l.strip("# ").strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()), "")
        out.append(f"{p.stem} ({first})")
    return "; ".join(out) or "(none yet)"


def app_key(app: str) -> str:
    return re.sub(r"[^\w]", "", (app or "unknown").lower())


def app_guide(app: str) -> str:
    p = SKILLS / f"app_{app_key(app)}.md"
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def read_skill(name: str) -> str:
    p = SKILLS / (re.sub(r"[^\w\-]", "", name) + ".md")
    return p.read_text(encoding="utf-8") if p.exists() else f"no skill named {name}. Available: {skill_index()}"


def save_skill(name: str, body: str) -> str:
    name = re.sub(r"[^\w\-]", "", name)[:40]
    if not name or not body.strip():
        return "learn needs a name and some lines"
    p = SKILLS / f"{name}.md"
    if p.exists():  # 덮어쓰지 않고 옛 것은 남김
        p.rename(p.with_suffix(f".{int(time.time())}.bak"))
    p.write_text(body.strip() + "\n", encoding="utf-8")
    log(f"  스킬 저장: {name}")
    return f"saved skill {name}"


VOCAB = os.environ.get("QDIVE_VOCAB", "배틀넷, 하스스톤, 카카오톡, 크롬, 탭, 메모장, 작업 표시줄, 새 소식, 닫아, 켜봐, 클릭해")


def vocab() -> str:
    """받아쓰기 힌트: 자주 쓰는 앱·게임 이름 + 사용자가 기억시킨 이름들."""
    extra = ""
    mem = SKILLS / "memory.md"
    if mem.exists():
        extra = " ".join(re.findall(r"[가-힣A-Za-z.]{2,}(?=\s*=)", mem.read_text(encoding="utf-8")))[:200]
    return (VOCAB + (", " + extra if extra else ""))[:400]


async def transcribe(wav_b64: str) -> str:
    files = {"file": ("a.wav", base64.b64decode(wav_b64), "audio/wav")}
    r = await http.post(WHISPER_URL, files=files, data={"language": "ko", "model": "whisper-1", "prompt": vocab()})
    r.raise_for_status()
    return (r.json().get("text") or "").strip()


def _zoom_crop(jpeg_b64: str, pt: tuple, frac: float = 0.33, up: int = 4) -> tuple:
    """첫 추측 둘레(가로·세로 1/3)를 잘라 4배로 키운다. (그림 b64, 왼쪽, 위, 너비, 높이: 모두 0~1000 눈금)"""
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(jpeg_b64))).convert("RGB")
    W, H = im.size
    w, h = int(W * frac), int(H * frac)
    x = int(min(max(pt[0] / 1000 * W - w / 2, 0), W - w))
    y = int(min(max(pt[1] / 1000 * H - h / 2, 0), H - h))
    b = io.BytesIO()
    im.crop((x, y, x + w, y + h)).resize((w * up, h * up), Image.LANCZOS).save(b, "JPEG", quality=90)
    return base64.b64encode(b.getvalue()).decode(), x / W * 1000, y / H * 1000, w / W * 1000, h / H * 1000


async def locate(frame: Frame, target: str) -> tuple[int, int] | None:
    """위치 찾기 두 번: 화면 전체에서 대강, 그 둘레를 키워서 다시. 작은 칸·버튼 28개 중 맞음 4 → 23 (0.25초 더 걸림, 2026-12-22)."""
    p = await _locate_once(frame.jpeg_b64, target)
    if not p or not GROUND_ZOOM:
        return p
    try:
        b64, x, y, w, h = await asyncio.to_thread(_zoom_crop, frame.jpeg_b64, p)
        q = await _locate_once(b64, target)
    except Exception as e:  # noqa: BLE001
        log("  확대 위치 찾기 오류:", repr(e)[:100])
        return p
    if not q or not (15 <= q[0] <= 985 and 15 <= q[1] <= 985):  # 잘라낸 그림 가장자리 = 그 안에 없음 → 첫 추측
        return p
    return round(x + q[0] / 1000 * w), round(y + q[1] / 1000 * h)


async def _locate_once(jpeg_b64: str, target: str) -> tuple[int, int] | None:
    """UI-Venus: 0~1000 눈금 좌표 (준 그림 기준)."""
    r = await http.post(GROUND_URL, json={
        "model": GROUND_MODEL, "temperature": 0, "max_tokens": 30,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg_b64}},
            {"type": "text", "text": f"Locate the UI element for: {target}\n"
                                     "Answer with the center point as (x, y) on a 0-1000 scale."}]}]})
    r.raise_for_status()
    out = r.json()["choices"][0]["message"]["content"] or ""
    m = re.search(r"(\d+)\s*,\s*(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


async def plan_commands(content: list, system: str):
    """계획 모델 답을 흘려 받으며 완성된 명령을 하나씩 내보낸다. python/learn 은 end 까지 묶어 하나로."""
    body = {
        "model": PLANNER_MODEL, "temperature": 0, "max_tokens": MAX_TOKENS, "stream": True,
        "chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": PLANNER_EFFORT,  # 생각 글 없이 명령만 (속도)
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
    }
    buf = ""
    block: list[str] | None = None

    def feed(line: str):
        nonlocal block
        if block is not None:
            if line.strip() == "end":
                cmd, block = "\n".join(block), None
                return cmd
            block.append(line.rstrip())
            return None
        t = line.strip().strip("`")
        if not t:
            return None
        glued = re.match(r"^(look|done)([a-z_].*)$", t)  # 'looksay ...' 처럼 줄바꿈이 빠진 것
        if glued:
            t = glued.group(2)
        if t.split(" ", 1)[0].lower() in BLOCK_CMDS:
            block = [t]
            return None
        return t

    async with http.stream("POST", PLANNER_URL, json=body) as r:
        if r.status_code != 200:
            raise RuntimeError(f"planner {r.status_code}: {(await r.aread())[:300]!r}")
        async for raw in r.aiter_lines():
            if not raw.startswith("data:"):
                continue
            data = raw[5:].strip()
            if data == "[DONE]":
                break
            try:
                buf += json.loads(data)["choices"][0]["delta"].get("content") or ""
            except (ValueError, KeyError, IndexError):
                continue
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                cmd = feed(line)
                if cmd:
                    yield cmd
    for line in (buf.split("\n") if buf else []):
        cmd = feed(line)
        if cmd:
            yield cmd
    if block:  # end 없이 끝난 블록도 실행
        yield "\n".join(block)


def build_content(s: Session, clip: list[Frame], wav_b64: str | None, text: str | None,
                  done: list[str], notes: list[str], results: list[str]) -> list:
    c: list = []
    n = len(clip)
    for i, f in enumerate(clip):
        ago = clip[-1].ts - f.ts
        label = "NOW (current screen)" if i == n - 1 else f"{ago:.1f}s before now"
        c.append({"type": "text", "text": f"Frame {i + 1}/{n}: {label}"})
        c.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + f.jpeg_b64}})
    if wav_b64:
        c.append({"type": "text", "text": "The user's spoken request:"})
        c.append({"type": "input_audio", "input_audio": {"data": wav_b64, "format": "wav"}})
    if text:
        c.append({"type": "text", "text": f"The user's request (speech-to-text, may have small errors): {text}"})
    if s.history:
        prev = []
        for h in s.history[-3:]:
            prev.append(f"- \"{h['req']}\" -> you did: {'; '.join(h['steps'][-8:]) or 'nothing'}")
        c.append({"type": "text", "text": "Earlier requests, FINISHED - background only, never redo or continue them. "
                  "Look at them only if the new request clearly refers back (a correction such as '아니', '다시', '그게 아니라', '방금 거'):\n"
                  + "\n".join(prev)})
    if s.interrupted:
        it = s.interrupted
        c.append({"type": "text", "text": f"The user cut you off while you were doing \"{it['req']}\" "
                  f"(steps done: {'; '.join(it['steps'][-6:]) or 'none'}). That old request is CANCELLED: do not continue it. "
                  "Do only the NEW request."})
    if s.watches:
        c.append({"type": "text", "text": "Active watches: " + "; ".join(f"{w['cond']} => {w['then']}" for w in s.watches)})
    mem = SKILLS / "memory.md"
    if mem.exists() and mem.read_text(encoding="utf-8").strip():
        c.append({"type": "text", "text": "Things the user asked you to remember (skill memory):\n" + mem.read_text(encoding="utf-8").strip()})
    guide = app_guide(s.app)
    if guide:
        c.append({"type": "text", "text": f"Your saved guide for this app (app_{app_key(s.app)}):\n{guide}"})
    if done:
        c.append({"type": "text", "text": "Steps already done for THIS request (do not repeat):\n" + "\n".join(done[-15:])})
    if notes:
        c.append({"type": "text", "text": "Your notes so far:\n" + "\n".join(notes)})
    for r in results[-3:]:
        c.append({"type": "text", "text": r})
    c.append({"type": "text", "text": "Continue with the tools." if TOOL_MODE == "native" else "Continue with command lines only."})
    return c


async def ask_pc(s: Session, rid: str, line: str, **extra) -> str:
    """PC 에 동작을 보내고 끝나길 기다린다. 결과 글이 있으면 돌려준다."""
    act_id = uuid.uuid4().hex[:8]
    fut = asyncio.get_running_loop().create_future()
    s.did[act_id] = fut
    s.act_log.append({"act": act_id, "line": line, "t": round(time.time(), 3)})
    await s.send(t="act", id=rid, act=act_id, line=line, **extra)
    try:
        return await asyncio.wait_for(fut, 70 if line.startswith(("python", "ui", "confirm")) else 8)
    except asyncio.TimeoutError:
        return "(no reply from the PC in time)"
    finally:
        s.did.pop(act_id, None)


async def wait_change(s: Session, since_seq: int) -> None:
    """동작 뒤 새 화면이 들어올 때까지 (최대 CHANGE_WAIT_S)."""
    await asyncio.sleep(SETTLE_S)
    end = time.time() + CHANGE_WAIT_S
    while time.time() < end:
        f = s.newest()
        if f and f.seq > since_seq:
            await asyncio.sleep(0.1)  # 그리는 중인 화면일 수 있어 한 박자 더
            return
        s.new_frame.clear()
        try:
            await asyncio.wait_for(s.new_frame.wait(), max(0.01, end - time.time()))
        except asyncio.TimeoutError:
            return


def clip_text(t: str) -> str:
    return t if len(t) <= RESULT_CHARS else t[:RESULT_CHARS] + f"\n... ({len(t) - RESULT_CHARS} more chars cut)"


DESTRUCTIVE_RE = re.compile(r"discard|don'?t save|do not save|저장\s*안\s*함|저장하지\s*않|버리기|삭제|delete|remove all|초기화|포맷|format\s+(?:the\s+)?(?:disk|drive|volume|usb|partition)|(?:disk|drive|volume)\s+format|^\S+\s+\x22?format\.*\x22?$", re.I)
CONT = "(supervisor continues) "
SUP_TYPING = "  (your supervisor is still typing the rest of this instruction; do this part now, more follows)"


def literal_newlines(cmd: str) -> str:
    """type RECTANG\\nT\\n… 처럼 글자 그대로의 \\n 은 진짜 줄바꿈(Enter)으로. 다른 역슬래시(경로)가 섞이면 그대로 둠."""
    m = re.match(r'^type\s+"?(.*?)"?\s*$', cmd, re.S)
    if not m or "\\n" not in m.group(1):
        return cmd
    body = m.group(1)
    if re.search(r"\\[^n]", body) or re.search(r"[A-Za-z]:\\n", body):
        return cmd
    return 'type "' + body.replace("\\n", "\n") + '"'


_SECRET_RE = re.compile(r"(?:비밀번호|암호|패스워드|password|passwd|pw|pin|PIN)\s*(?:은|는|:|=|가)?\s*([^\s,]{3,})", re.I)


def secrets_in(text: str) -> list[str]:
    return [m.group(1).strip("'\"()") for m in _SECRET_RE.finditer(text or "") if len(m.group(1).strip("'\"()")) >= 3]


def mask_text(source: str, text: str) -> str:
    for sec in secrets_in(source):
        text = text.replace(sec, "****").replace(json.dumps(sec, ensure_ascii=False)[1:-1], "****")
    return text


def mask_secrets(s: Session, text: str) -> str:
    for sec in secrets_in((s.current.get("req") or "") + " " + (s.goal or "")):
        text = text.replace(sec, "****")
    return text


def unescape_quoted(cmd: str) -> str:
    """type/say "..." 안을 모델이 JSON 처럼 \\ 로 쓴 경우(D:\\\\freefall) 한 번 풀어 준다.
    \\ 가 하나도 없으면 그대로 둔다 (D:\\freefall 의 \\f 를 폼피드로 바꾸지 않게)."""
    m = re.match(r'^(type|say)\s+"(.*)"\s*$', cmd, re.S)
    if not m or "\\\\" not in m.group(2):
        return cmd
    try:
        inner = json.loads('"' + m.group(2) + '"')
    except ValueError:
        return cmd
    return f'{m.group(1)} "{inner}"'


OVERLAY_TRIES = 4  # 이만큼 되돌려 보낸 뒤에는 사용자에게 말하고 통과 (막다른 길이 되지 않게)


def note_seen(s: Session, arg: str, out: str) -> None:
    """see 결과로 큰 도면과 겹쳐 본 그림을 적어 둔다."""
    m = re.match(r'^"?(.*?\.(?:png|jpe?g|bmp|tiff?))', arg.strip(), re.I)
    d = re.search(r"(\d{3,5})x(\d{3,5}) px", out)
    if not m or not d or "attached" not in out:
        return
    name = re.split(r"[\\/]", m.group(1))[-1].lower()
    if "overlay" in name:
        s.overlays.add(name)
    elif max(int(d.group(1)), int(d.group(2))) >= 2000 and not re.match(r"(grid|cells|pieces)", name):
        s.big_plans.add(name)


def overlay_missing(s: Session, cmd: str) -> bool:
    """큰 도면을 보고 만드는 일에서, 도면마다 겹쳐 본 그림이 없는데 첫 도형을 만들려 하나. OVERLAY_TRIES 번까지만 되돌려 보낸다."""
    return bool(s.big_plans and len(s.overlays) < len(s.big_plans) and s.overlay_told <= OVERLAY_TRIES
                and re.match(r'^type\s+"?(box|RECTANG|PLINE|LINE)\b', cmd))


async def do_cmd(s: Session, rid: str, cmd: str, st: dict) -> tuple[str, str | None]:
    """명령 하나 실행. (모델에게 돌려줄 결과 글, 흐름: None / 'look' / 'done')"""
    cmd = literal_newlines(unescape_quoted(cmd))
    hm = re.match(r"^(focus|click_ui2?|set_ui|ui)\s+(.*)$", cmd, re.S)
    if hm:  # 이름에 붙은 따옴표 떼기: focus "Hancom Office 2022", set_ui "찾을 내용 : ALT+E" = 갑 (사무 HWP: 따옴표 때문에 못 찾음)
        h2, rest2 = hm.group(1), hm.group(2)
        if h2 == "set_ui" and "=" in rest2:
            nm, val = rest2.split("=", 1)
            cmd = f"set_ui {nm.strip().strip(chr(34)).strip(chr(39))} = {val.strip().strip(chr(34))}"
        else:
            cmd = f"{h2} {rest2.strip().strip(chr(34)).strip(chr(39))}"
    if re.match(r"^(click|double_click|click_ui2?)\b", cmd) and DESTRUCTIVE_RE.search(cmd):
        log(f"  [{rid}] 막음(지우는 버튼): {cmd[:80]}")
        return ("blocked: that button throws work away (Discard / Don't save / Delete). Never press it; "
                "choose the safe option (Later / Cancel / Save) or ask the user with say."), None
    if s.director is not None and overlay_missing(s, cmd):  # type 등 모든 갈래보다 앞에서 봐야 함 (3회차: 뒤에 있어 한 번도 안 걸림)
        s.overlay_told += 1
        todo = sorted(s.big_plans)
        log(f"  [{rid}] 겹쳐 보기 전 만들기 → 되돌려 보냄 ({s.overlay_told}번째, 겹쳐 본 그림 {len(s.overlays)}/{len(todo)})")
        if s.overlay_told > OVERLAY_TRIES:
            await s.send(t="act", id=rid, line='say "도면과 겹쳐 확인하지 못한 채로 만들기를 시작해요"')
        else:
            st["done"].append("building was sent back: the outlines are not checked on the drawings yet")
            return (f"not yet: {len(todo)} drawing sheet(s) ({', '.join(todo)}) but only {len(s.overlays)} overlay(s) looked at. "
                    "Do this for each sheet now, before any box (read_plan skill, steps 5 and 6), filling in labels, mm and positions you read:\n"
                    "python\nfrom plan_tools import Plan\np = Plan(r\"<path of the sheet>\", x=[(\"<label>\", <mm>), ...], y=[(\"<label>\", <mm>), ...], "
                    "px={\"<label>\": <0-1000>, ...})\np.cells(r\"D:\\freefall\\work\\cells_<sheet>.png\")\nend\n"
                    "see the cells image in close-ups, write the 0/1 rows, then\npython\n...same Plan line...\nb = p.boxes([<rows, top first>])\n"
                    "p.overlay(b, r\"D:\\freefall\\work\\overlay_<sheet>.png\")\np.add_floor(\"<sheet>\", b, <z0>, <height>)\nend\n"
                    "see the overlay, correct the rows until red covers exactly the building."), "look"
    parts = re.split(r"[ \n]", cmd, maxsplit=1)
    head, rest = parts[0].lower().rstrip(":"), (parts[1] if len(parts) > 1 else "")
    done, timing = st["done"], st["timing"]
    if head == "done":
        return "ok", "done"
    if head == "look":
        st["look_n"] = max(1, min(4, int(re.sub(r"[^\d]", "", rest) or 1)))
        return "ok", "look"
    if head == "drag":
        src, _, dst = rest.partition("=>")
        f = s.newest()
        t1 = time.time()
        p1, p2 = await asyncio.gather(locate(f, src.strip()), locate(f, dst.strip()))
        timing.setdefault("first_locate", time.time() - t1)
        if not p1 or not p2:
            done.append(f"{cmd}  -> not found")
            return f"could not find {'the thing to drag' if not p1 else 'the drop place'} on the current screen", "look"
        await ask_pc(s, rid, f"drag {p1[0]} {p1[1]} {p2[0]} {p2[1]}", target=cmd)
        timing.setdefault("first_act", time.time() - st["t0"])
        done.append(cmd)
        return f"dragged from ({p1[0]}, {p1[1]}) to ({p2[0]}, {p2[1]})", None
    if head in ("click", "double_click", "mark"):
        target = rest.strip() or st["heard"]
        t1 = time.time()
        pt = await locate(s.newest(), target)
        timing.setdefault("first_locate", time.time() - t1)
        if not pt:
            done.append(f"{cmd}  -> not found")
            return f"could not find '{target}' on the current screen", "look"
        if head == "mark":
            await ask_pc(s, rid, f"mark circle {pt[0]} {pt[1]}", target=cmd)
            done.append(cmd)
            return f"marked at ({pt[0]}, {pt[1]})", None
        await ask_pc(s, rid, f"{head} {pt[0]} {pt[1]}", target=cmd)
        timing.setdefault("first_act", time.time() - st["t0"])
        done.append(cmd)
        return f"{head}ed at ({pt[0]}, {pt[1]}) on a 0-1000 grid of the window", None
    if head == "say":
        cmd = mask_secrets(s, cmd)  # 말에는 비밀번호를 **** 로
    if head == "say" and FAST:
        # 말은 기다리지 않음: 다음 동작이 말 끝나길 기다리지 않게 (PC 는 순서대로 처리)
        asyncio.create_task(ask_pc(s, rid, cmd, target=cmd))
        done.append(cmd)
        return "said", None
    if head in ("type", "key", "scroll", "say"):
        out = await ask_pc(s, rid, cmd, target=cmd)
        timing.setdefault("first_act", time.time() - st["t0"])
        done.append(cmd)
        return ("said" if head == "say" else "done") + ("" if out in ("ok", "") else f": {out}"), None
    if head == "wait":
        await asyncio.sleep(min(10.0, float(re.sub(r"[^\d.]", "", rest) or 1)))
        done.append(cmd)
        return "waited", "look"
    if head == "clear":
        await ask_pc(s, rid, "clear", target=cmd)
        return "cleared", None
    if head == "confirm":
        ans = await ask_pc(s, rid, cmd, target=cmd)
        done.append(f"{cmd} -> {ans}")
        if ans.strip() == "cancel":
            await s.send(t="act", id=rid, line='say "취소했어요"')
            return "the user cancelled", "done"
        return "the user approved", None
    if head == "watch":
        cond, _, then = rest.partition("=>")
        if any(w["cond"] == cond.strip().strip('"') for w in s.watches):
            done.append(cmd)
            return "already watching exactly that; do not add it again (in a game, use wait 5 then look)", None
        if cond.strip() and then.strip():
            s.watches = (s.watches + [{"cond": cond.strip().strip('"'), "then": then.strip().strip('"'),
                                       "long": bool(LONG_RE.search(st.get("heard", "")))}])[-8:]
            log(f"  감시 시작: {cond.strip()} => {then.strip()}")
            await s.send(t="watch", watches=[w["cond"] for w in s.watches])
        done.append(cmd)
        return "watching", None
    if head == "unwatch":
        s.watches = []
        await s.send(t="watch", watches=[])
        done.append(cmd)
        return "no watches now", None
    if head == "note":
        st["notes"].append(rest.strip().strip('"'))
        st["notes"][:] = st["notes"][-12:]
        return "noted", None
    if head == "handoff":  # 사람 차례: 비밀번호·인증서 PIN·OTP·캡차는 사람이 직접. 사용자가 "계속" 할 때까지 멈춤
        msg = rest.strip().strip('"') or "여기는 직접 입력해 주세요. 다 되면 '계속'이라고 써 주세요."
        await ask_pc(s, rid, f'say "{msg[:150]}"', target=cmd)
        await s.send(t="handoff", text=msg)
        s.handoff_ev = asyncio.Event()
        log(f"  [{rid}] 사람 차례: {msg[:80]}")
        t_h = time.time()
        try:
            await asyncio.wait_for(s.handoff_ev.wait(), HANDOFF_WAIT_S)
            res = "the user finished their part and said to continue; check the screen (e.g. logged in?) and go on"
        except asyncio.TimeoutError:
            res = "the user did not continue in time; stop here and say so"
        s.handoff_ev = None
        st["t0"] += time.time() - t_h  # 사람이 입력한 시간은 시간 한도에서 뺌
        done.append(cmd)
        return res, "look"
    if head in PC_CMDS:
        out = await ask_pc(s, rid, cmd, target=cmd)
        if head == "see" and s.director is not None:
            note_seen(s, rest, str(out or ""))
        if head == "ui" and out:
            names = []
            for ln in str(out).splitlines():
                parts = [x.strip() for x in ln.split("|")]
                if len(parts) >= 3 and parts[1]:
                    names.append(parts[1])
            if names:
                s.ui_names = list(dict.fromkeys(names + s.ui_names))[:300]
        if head == "python" and s.director is not None and out and len(out.strip()) > 40 and not re.search(r"Traceback|Error", out):
            s.dir_facts = out.strip()[:3000]  # 계산한 목록을 고정해 두고 다시 묻지 않게 (r7: 다시 계산 5번)
        done.append(cmd.split("\n", 1)[0] + (" (code ran)" if head == "python" else ""))
        return clip_text(out), (None if head in ("open", "click_ui", "click_ui2", "set_ui", "focus") else "look")
    if head == "skill":
        done.append(cmd)
        return clip_text(read_skill(rest.strip())), "look"
    if head == "learn":
        first, _, body = cmd.partition("\n")
        done.append(first)
        return save_skill(first.split(" ", 1)[1] if " " in first else "", body), "look"
    log("  (모르는 명령)", cmd[:120])
    return f"unknown command: {cmd[:80]}", None


ROUND_EDGE = int(os.environ.get("ROUND_EDGE", "960"))  # 2번째 차례부터 두뇌에 보내는 화면 긴 변(그림 토큰 ~1200→~680). 위치 찾기는 원본 그대로


def small_jpeg(b64: str, edge: int = ROUND_EDGE) -> str:
    if not edge:
        return b64
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(base64.b64decode(b64)))
        if max(im.size) <= edge:
            return b64
        im.thumbnail((edge, edge))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=85)
        return base64.b64encode(out.getvalue()).decode()
    except Exception:  # noqa: BLE001
        return b64


def frames_msg(clip: list[Frame], lead: str) -> list:
    c = [{"type": "text", "text": lead}]
    for i, f in enumerate(clip):
        ago = clip[-1].ts - f.ts
        c.append({"type": "text", "text": "NOW (current screen)" if i == len(clip) - 1 else f"{ago:.1f}s before now"})
        c.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + f.jpeg_b64}})
    return c


KEEP_MSGS = int(os.environ.get("KEEP_MSGS", "40"))  # 긴 일(게임)에서 문맥(32k)이 넘치지 않게 최근 대화만


def trimmed(messages: list) -> list:
    """시스템 + 첫 요청 + 최근 KEEP_MSGS 개. 도구 결과가 짝(assistant tool_calls) 없이 남지 않게 assistant 에서 자른다."""
    if len(messages) <= 2 + KEEP_MSGS:
        return messages
    tail = messages[-KEEP_MSGS:]
    while tail and tail[0]["role"] != "assistant":
        tail = tail[1:]
    note = {"role": "user", "content": [{"type": "text", "text": "(Older steps of this long job were removed to save space; continue from the latest screen.)"}]}
    return messages[:2] + [note] + tail


DEBUG_DIR = Path(os.environ.get("QDIVE_DEBUG_DIR", str(Path.home() / "deepdive-debug")))


def save_debug_frame(s: Session, rid: str, rnd: int) -> None:
    """판단에 쓴 화면을 남겨 둔다 (모델이 무엇을 봤는지 나중에 확인). 최근 300장만."""
    f = s.newest()
    if not f:
        return
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        (DEBUG_DIR / f"{time.strftime('%H%M%S')}_{rid}_{rnd:03d}.jpg").write_bytes(base64.b64decode(f.jpeg_b64))
        old = sorted(DEBUG_DIR.glob("*.jpg"))
        for x in old[:-300]:
            x.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        log("  (화면 저장 실패)", repr(e)[:100])


def strip_old_images(messages: list, keep_last: int = 1) -> None:
    """오래된 화면 사진은 글로 바꿔 대화 길이를 줄인다 (최근 keep_last 개 사용자 메시지의 사진만 남김)."""
    users = [m for m in messages if m["role"] == "user" and isinstance(m["content"], list)]
    for m in users[:-keep_last]:
        out, prev = [], None
        for x in m["content"]:
            keep = prev is not None and prev.get("type") == "text" and prev.get("text") == "Image file you asked to see:"
            out.append(x if (x.get("type") != "image_url" or keep) else {"type": "text", "text": "(older screen, removed)"})
            prev = x
        m["content"] = out  # see 로 본 그림 파일(도면)은 남김: 앞부분이 그대로라 캐시도 그대로


# 빠른 길(2026-12-21): 생각 없이 '- ' 명령 줄을 흘려 받아 한 줄씩 바로 실행 + 화면·입력 중 글을 미리 읽혀 둠.
# Muse: 답 앞에 assistant "-" 를 미리 채우면 생각(reasoning)을 건너뛴다. 빈 칸으로 채우면 바로 멈춰서 "-" 한 글자가 필요.
FAST = os.environ.get("FAST", "1") == "1"
FAST_MAX_TOKENS = int(os.environ.get("FAST_MAX_TOKENS", "3000"))  # 600 이면 긴 python 블록(calc.py)이 잘려 SyntaxError 로 맴돎 (r19)
_CMD_LIST = (SYSTEM.split("Reply ONLY with command lines, one per line:\n", 1)[1].split("\n\nRequests about files", 1)[0]
             .replace("{heard}", "").replace('"짧은 한국어"', '"<your Korean words>"'))  # 자리 표시 글을 그대로 말하던 것 막음
SYSTEM_FAST = (SYSTEM_NATIVE.replace("act only through the tools", "act only through command lines")
               .replace("Put every step you can already see into ONE turn", "Write every step you can already see in ONE reply")
               + "\n\nReply ONLY with command lines, one per line, each starting with '- ' (no other text):\n" + _CMD_LIST
               + "\ndrag <thing> => <place>   press on one thing, drag it to another place, release"
               + "\nclick_ui <exact name>   click a UI element by its exact name from ui (more reliable than click for menus, tabs, list items)"
               + "\nhandoff \"<Korean message>\"   hand a step to the user (passwords, PINs, OTP, CAPTCHA) and wait until they say 계속"
               + "\nset_ui <field name> = <value>   fill a named field in one step (clicks it, selects all, types the value)"
               + "\nfocus <window name>     bring a running app's window to the front (to switch apps; better than alt+tab or a search box)"
               + "\nsee <path>              look at an image file directly (plans, screenshots, photos); no need to open a viewer to read one"
               + "\nsee <path> <x0> <y0> <x1> <y1>   a close-up of that part of the image (0-1000 grid of the image, enlarged): for small text, numbers, corners"
               + "\nTo close the front window or a viewer, use key alt+f4 (more reliable than clicking a small X).")


def fast_system(s: Session) -> str:
    # 앱 이름은 지시문에 넣지 않음(바뀌면 지시문 전체 캐시가 깨짐) → 화면 뒤 글에 "App in front" 로 넣는다
    return SYSTEM_FAST.replace('"{app}"', "given after the screen (App in front)").replace("{app_key}", "<app>").replace("{skills}", skill_index())


def _frame_head(s: Session, text: str | None = None) -> list:
    """build_content 의 앞부분과 똑같이 (화면 → 지시 글) — 미리 읽기가 실제 요청의 앞부분과 토큰이 맞아야 캐시가 쓰인다."""
    c: list = []
    clip = [s.pin] if s.pin is not None else s.clip()
    n = len(clip)
    for i, f in enumerate(clip):
        label = "NOW (current screen)" if i == n - 1 else f"{clip[-1].ts - f.ts:.1f}s before now"
        c.append({"type": "text", "text": f"Frame {i + 1}/{n}: {label}"})
        c.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + f.jpeg_b64}})
    c.append({"type": "text", "text": f"App in front: {s.app or 'unknown'} (its guide/lesson name: app_{app_key(s.app)})"})
    if text:
        c.append({"type": "text", "text": f"The user's request (speech-to-text, may have small errors): {text}"})
    return c


def cancel_warm(s: Session) -> None:
    t = s.warm_task
    if t is not None and not t.done():
        t.cancel()  # 흘려 받기 연결을 끊으면 llama.cpp 도 그 요청을 멈춘다
    s.warm_task = None


async def _warm(s: Session, text: str | None, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
        if s.busy or not s.frames:
            return
        body = {"model": PLANNER_MODEL, "temperature": 0, "max_tokens": 1, "stream": True, "id_slot": 0, "cache_prompt": True,
                "reasoning_effort": PLANNER_EFFORT,
                "messages": [{"role": "system", "content": fast_system(s)}, {"role": "user", "content": _frame_head(s, text)}]}
        t = time.time()
        async with http.stream("POST", PLANNER_URL, json=body) as r:
            async for _ in r.aiter_lines():
                pass
        log(f"  미리 읽기({'입력 중' if text else '화면'}) {time.time() - t:.2f}s")
    except asyncio.CancelledError:
        pass
    except Exception as e:  # noqa: BLE001
        log("  미리 읽기 오류:", repr(e)[:120])


def schedule_warm(s: Session, text: str | None = None, delay: float = 0.4) -> None:
    if not FAST or s.busy:
        return
    cancel_warm(s)
    s.warm_task = asyncio.create_task(_warm(s, text, delay))


HANDOFF_WAIT_S = float(os.environ.get("HANDOFF_WAIT_S", "600"))
KNOWN_HEADS = ("handoff", "click", "double_click", "drag", "type", "key", "scroll", "ui", "note", "python", "open", "skill", "learn", "watch", "set_ui",
               "unwatch", "mark", "clear", "confirm", "wait", "look", "say", "done", "focus", "see", "click_ui", "click_ui2")


async def stream_lines(messages: list, think: bool, prefill: str = "-", raw_sink: list | None = None):
    """명령 줄을 흘려 받아 완성되는 대로 내보낸다. think=False 면 '-' 를 미리 채워 생각을 건너뛴다."""
    msgs = list(messages)
    if not think:
        msgs.append({"role": "assistant", "content": prefill, "recipient": "user"})
    body = {"model": PLANNER_MODEL, "temperature": 0, "max_tokens": FAST_MAX_TOKENS, "stream": True, "id_slot": 0,
            "cache_prompt": True, "reasoning_effort": PLANNER_EFFORT, "messages": msgs}
    if os.environ.get("DEBUG_MSGS"):
        import hashlib
        sig = [hashlib.md5(json.dumps(m.get("content"), ensure_ascii=False).encode()).hexdigest()[:6] if isinstance(m.get("content"), str)
               else [hashlib.md5(json.dumps(x, ensure_ascii=False).encode()).hexdigest()[:6] for x in m["content"]][:4] for m in msgs]
        log("    msgs sig", sig)
    buf = "" if think else prefill
    buf_all = buf
    block: list[str] | None = None

    pend = {"t": None}

    def feed(line: str):
        nonlocal block
        if pend["t"] is not None:  # type "… 안의 줄바꿈: 닫는 따옴표가 나올 때까지 한 명령으로 모음
            pend["t"] += "\n" + line.rstrip()
            if pend["t"].count('"') % 2 == 0:
                t, pend["t"] = pend["t"], None
                return t
            return None
        t = re.sub(r"^\s*-\s?", "", line.rstrip()).strip("`")
        if block is None:
            # 말글과 명령이 한 줄에 붙은 것: "…확인할게요.- python" → 뒤의 명령만
            g = re.search(r"[.!?。요다]\s*-\s*(" + "|".join(KNOWN_HEADS) + r")\b(.*)$", t)
            if g and t.split(" ", 1)[0].lower() not in KNOWN_HEADS:
                t = g.group(1) + g.group(2)
        if block is None and re.match(r'^(type|say)\s+"', t.strip()) and t.count('"') % 2 == 1:
            pend["t"] = t.strip()
            return None
        if block is not None:
            if t.strip() == "end":
                cmd, block = "\n".join(block), None
                return cmd
            block.append(t)
            return None
        t = t.strip()
        if not t:
            return None
        if t.split(" ", 1)[0].lower() in BLOCK_CMDS:
            block = [t]
            return None
        return t

    async with http.stream("POST", PLANNER_URL, json=body) as r:
        if r.status_code != 200:
            raise RuntimeError(f"planner {r.status_code}: {(await r.aread())[:300]!r}")
        async for raw in r.aiter_lines():
            if not raw.startswith("data:"):
                continue
            data = raw[5:].strip()
            if data == "[DONE]":
                break
            try:
                piece = json.loads(data)["choices"][0]["delta"].get("content") or ""
                buf += piece
                buf_all += piece
            except (ValueError, KeyError, IndexError):
                continue
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                cmd = feed(line)
                if cmd:
                    yield cmd
    for line in (buf.split("\n") if buf else []):
        cmd = feed(line)
        if cmd:
            yield cmd
    if raw_sink is not None:
        raw_sink.append(buf_all)
    if pend["t"] is not None:
        yield pend["t"] + '"'
    if block:
        yield "\n".join(block)


async def _aiter(items):
    for x in items:
        yield x


SPEC_PAUSE = float(os.environ.get("SPEC_PAUSE", "0.0"))  # 클라이언트가 이미 0.3초 멈춤 뒤에 보냄  # 입력이 이만큼 멈추면 미리 생각 시작


def _norm(t: str) -> str:
    return re.sub(r"[\s.,!?~\"'·…]+", "", t or "")


def cancel_spec(s: Session) -> None:
    t = s.spec_task
    if t is not None and not t.done():
        t.cancel()
    s.spec_task = None


def auto_skills(text: str) -> list:
    """스킬 파일 둘째 줄 'when: 낱말|낱말' 에 걸리면 그 스킬 전문을 바로 넣는다 (생각 없는 길은 skill 명령을 스스로 잘 안 부름)."""
    out = []
    for f in sorted(SKILLS.glob("*.md")):
        lines = f.read_text(encoding="utf-8").splitlines()
        w = next((l[5:].strip() for l in lines[:4] if l.lower().startswith("when:")), "")
        u = next((l[7:].strip() for l in lines[:4] if l.lower().startswith("unless:")), "")
        if w and text and re.search(w, text, re.I) and not (u and re.search(u, text, re.I)):
            body = "\n".join(l for l in lines if not l.lower().startswith(("when:", "unless:")))
            out.append({"type": "text", "text": f"Skill {f.stem} (use it):\n{body}"})
    return out


def first_messages(s: Session, heard: str, notes: list) -> list:
    ctx = []
    if s.director is not None and s.goal:
        ctx = [{"type": "text", "text": f"This instruction comes from your supervisor, who is working on the goal: {s.goal}\n"
                                        "Do ONLY this instruction now, in the app the goal names; the supervisor gives the next steps."}]
        if s.dir_facts:
            ctx.append({"type": "text", "text": "Values already computed with python (use them exactly):\n" + s.dir_facts})
        cur = next((x for x in s.dsteps if x["status"] == "current"), None)
        if cur:
            ctx.append({"type": "text", "text": f"Current step {cur['n']}: {cur['text']} — it is done when: {cur['done_when']}. "
                                                "Finish by checking that condition (ui / python / screen) and report what you saw."})
    content = _frame_head(s, heard) + ctx + auto_skills(heard + " " + (s.goal if s.director is not None else "")) \
        + build_content(s, [], None, None, [], notes, [])[:-1] \
        + [{"type": "text", "text": "Continue with command lines only."}]
    return [{"role": "system", "content": fast_system(s)}, {"role": "user", "content": content}]


_CLAUSE_END = re.compile(r"(어서|아서|해서|여서|고서|면서|다음에|다음|후에|뒤에|고|,)\s+")


def split_clauses(text: str) -> list[str]:
    """'크롬 창 열어서 유튜브 켜 줘' → ['크롬 창 열어서', '유튜브 켜 줘']. '사과라고 써' 의 '라고' 는 자르지 않음."""
    out, start = [], 0
    for m in _CLAUSE_END.finditer(text):
        if m.group(1) == "고" and text[max(0, m.start() - 1):m.start()] in ("라", "하", "이"):
            continue
        if not text[start:m.start()].strip():
            continue  # '다음 줄에' 처럼 마디 첫머리의 낱말은 잇는 말이 아님
        piece = text[start:m.end()].strip()
        if piece:
            out.append(piece)
        start = m.end()
    rest = text[start:].strip()
    if rest:
        out.append(rest)
    return out


STILL_TYPING = ("The user is still typing; this is only the first part of the request. Write command lines for what is "
                "written so far only. Do not write done or look.")


async def _chain_worker(s: Session, ch: dict) -> None:
    """마디(절)마다 차례로 명령 줄을 미리 만든다(자리 하나, 대화를 이어 가며 캐시 재사용). 실행은 Enter 뒤에만.
    뒤 마디가 바뀌면 그 마디부터만 다시 만든다. Enter 가 오면(ch['final']) 맞은 마디까지 만든 뒤 남은 부분('tail')을 이어 만든다."""
    try:
        while True:
            i = len(ch["hist"])  # 다 만든 마디 수
            if ch.get("final") is not None and i >= ch["keep"]:
                break
            if i >= len(ch["segs"]):
                ch["wake"].clear()
                if ch.get("final") is not None or i < len(ch["segs"]):
                    continue
                await ch["wake"].wait()
                continue
            seg = ch["segs"][i]
            if i == 0:
                msgs = first_messages(s, seg["text"], [])
                msgs[1]["content"] = msgs[1]["content"][:-1] + [{"type": "text", "text": STILL_TYPING}]
                ch["skills_in"] = {x["text"] for x in auto_skills(seg["text"])}
            else:
                extra = [x for x in auto_skills(seg["text"]) if x["text"] not in ch.setdefault("skills_in", set())]
                ch["skills_in"].update(x["text"] for x in extra)
                msgs = ch["hist"][i - 1] + [{"role": "user", "content": extra + [{"type": "text", "text": f"The user typed more: {seg['text']}\n{STILL_TYPING}"}]}]
            t = time.time()
            got: list[str] = []
            async for cmd in stream_lines(msgs, think=False):
                if cmd.split(" ", 1)[0].lower() in ("done", "look"):
                    break
                got.append(cmd)
                if i < len(ch["segs"]) and ch["segs"][i] is seg:
                    seg["lines"].append(cmd)
                    ch["ev"].set()
            if not (i < len(ch["segs"]) and ch["segs"][i] is seg) or len(ch["hist"]) != i:
                continue  # 만드는 동안 이 마디가 바뀜 → 버리고 새 마디로 다시
            seg["ready"] = True
            ch["ev"].set()
            ch["hist"].append(msgs + [{"role": "assistant", "content": "\n".join("- " + l for l in got) or "- note \"waiting\""}])
            log(f"  미리 생각 마디 {i + 1} {time.time() - t:.2f}s: '{seg['text']}' → {len(got)}줄")
        if ch["keep"] == 0:
            return
        tail = ch["tail"]
        extra = [x for x in auto_skills(ch["final"]) if x["text"] not in ch.get("skills_in", set())]
        msgs = ch["hist"][ch["keep"] - 1] + [{"role": "user", "content": extra + [{"type": "text", "text":
                                              f"The user pressed Enter. The full request is: {ch['final']}\n"
                                              "Continue with command lines for whatever is not covered yet (done when the whole request is complete)."}]}]
        ch["msgs"] = ch["hist"][ch["keep"] - 1]
        async for cmd in stream_lines(msgs, think=False):
            tail["lines"].append(cmd)
            ch["ev"].set()
        ch["msgs_tail"] = msgs
    except asyncio.CancelledError:
        pass
    except Exception as e:  # noqa: BLE001
        log("  미리 생각 오류:", repr(e)[:160])
    finally:
        ch["tail"]["ready"] = True
        for seg in ch["segs"]:
            seg["ready"] = True
        ch["ev"].set()


def schedule_spec(s: Session, partial: str) -> None:
    """입력 중(0.3초 멈춤마다): 마디 목록을 맞춰 두고, 바뀐 마디부터 다시 만든다."""
    if not FAST or s.busy or not partial or not s.frames:
        return
    parts = split_clauses(partial)
    ch = s.spec if s.spec.get("segs") is not None else None
    if ch is not None and s.spec_task is not None and not s.spec_task.done():
        k = 0
        while k < len(ch["segs"]) and k < len(parts) and _norm(ch["segs"][k]["text"]) == _norm(parts[k]):
            k += 1
        if k >= 1:  # 앞 마디는 살리고, 바뀐 마디부터 갈아 끼움
            del ch["segs"][k:]
            del ch["hist"][k:]
            for p in parts[k:]:
                ch["segs"].append({"text": p, "lines": [], "ready": False})
            ch["wake"].set()
            return
    cancel_spec(s)
    ch = {"segs": [{"text": p, "lines": [], "ready": False} for p in parts], "ev": asyncio.Event(), "wake": asyncio.Event(),
          "hist": [], "msgs": [], "tail": {"lines": [], "ready": False}, "final": None, "keep": 0}
    s.spec = ch
    s.spec_task = asyncio.create_task(_chain_worker(s, ch))


class _Pre:
    """미리 만든 줄 흐름 + 그 마디 대화(run_fast 가 다음 차례에 캐시를 이어 씀)."""
    def __init__(self, agen, chain):
        self.agen, self.chain = agen, chain

    def __aiter__(self):
        return self.agen


async def take_spec(s: Session, final: str):
    """Enter: 최종 문장의 앞 마디들이 미리 만든 마디와 같으면, 그 줄들을 (만드는 중이면 나오는 대로) 먼저 내보내고
    남은 부분은 이어 만들어 내보낸다. 하나도 안 맞으면 None (보통 길)."""
    ch = s.spec
    s.spec = {}
    if not ch or ch.get("segs") is None:
        cancel_spec(s)
        return None
    parts = split_clauses(final)
    k = 0
    while k < len(ch["segs"]) and k < len(parts) and _norm(ch["segs"][k]["text"]) == _norm(parts[k]):
        k += 1
    # 마지막 미완성 마디가 최종 마디의 앞부분일 뿐이면 그 마디는 버림(위에서 이미 제외됨)
    if k == 0:
        cancel_spec(s)
        return None
    ch["keep"], ch["final"] = k, final
    del ch["segs"][k:]
    ch["wake"].set()
    task = s.spec_task
    s.spec_task = None

    async def gen():
        sent: set = set()
        for seg in ch["segs"] + [ch["tail"]]:
            i = 0
            while True:
                while i < len(seg["lines"]):
                    line = seg["lines"][i]
                    i += 1
                    k = line.splitlines()[0]
                    if k.split(" ", 1)[0].lower() == "open" and k in sent:
                        continue  # 마디마다 같은 동작을 또 만든 것(예: open calc 두 번)은 한 번만
                    sent.add(k)
                    yield line
                if seg["ready"]:
                    break
                ch["ev"].clear()
                if i < len(seg["lines"]) or seg["ready"]:
                    continue
                await ch["ev"].wait()
        if task is not None:
            await task
    return _Pre(gen(), ch)


# ③ 손 보조(2026-12-21 3단 구조): Muse 가 생각하는 틈(줄이 안 나오는 동안)에 작은 손 모델이 멈추지 않고 빈틈을 메움.
# 안전한 동작만: 막고 있는 대화상자 확인·닫기, 로딩 기다림. 나머지는 Muse 가 함.
HAND_ASSIST = os.environ.get("HAND_ASSIST", "0") == "1"  # 12-21 15:00 실사용에서 Later·Discard 를 스스로 누름 → 기본 끔
HAND_URL = os.environ.get("HAND_URL", "http://127.0.0.1:8450/v1/chat/completions")
HAND_MODEL = os.environ.get("HAND_MODEL", "hand-base")
HAND_GAP = float(os.environ.get("HAND_GAP", "1.2"))
HAND_SYS = ("You are the fast hand of a computer agent. The main brain is thinking right now; you fill the gap. "
            "Look at the screen. ONLY if a small popup or dialog in front of the task app shows one of these buttons: "
            "OK, 확인, 예, Yes, 닫기, Close, reply with ONE line: click <x> <y> <button text> (0-1000 grid, on that button). "
            "If a page is still loading, reply: wait. Otherwise reply exactly: none.")
_HAND_OK = re.compile(r"^(none|wait|click \d{1,4} \d{1,4} .+)$")
_HAND_ALLOW = re.compile(r"^(ok|확인|예|yes|닫기|close)$", re.I)


async def hand_assist(s: Session, rid: str, st: dict) -> None:
    try:
        while True:
            await asyncio.sleep(0.4)
            if time.time() - s.exec_t < HAND_GAP or s.live_notes:
                continue
            f = s.newest()
            if not f:
                continue
            goal = s.current.get("req", "")
            body = {"model": HAND_MODEL, "temperature": 0, "max_tokens": 16, "chat_template_kwargs": {"enable_thinking": False},
                    "messages": [{"role": "system", "content": HAND_SYS},
                                 {"role": "user", "content": [
                                     {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + small_jpeg(f.jpeg_b64, 640)}},
                                     {"type": "text", "text": f"Task: {goal}\nLast steps: " + "; ".join(st["done"][-5:])}]}]}
            try:
                r = await http.post(HAND_URL, json=body, timeout=5)
                line = ((r.json()["choices"][0]["message"].get("content") or "").strip().splitlines() or ["none"])[0].strip().lower()
            except Exception:  # noqa: BLE001
                continue
            if not _HAND_OK.match(line) or line in ("none",) or not s.busy:
                continue
            if line.startswith("click"):
                parts = line.split(" ", 3)
                label = parts[3].strip().strip('"\'') if len(parts) > 3 else ""
                if not _HAND_ALLOW.match(label):
                    continue  # 허용한 버튼(OK/확인/예/닫기)만. Later·Discard·저장 안 함 등은 절대 안 누름
                line = " ".join(parts[:3])
            if time.time() - s.exec_t < HAND_GAP:  # 그사이 Muse 가 동작을 냄 → 양보
                continue
            if line == "wait":
                s.exec_t = time.time()
                continue
            s.exec_t = time.time()
            out = await ask_pc(s, rid, line, target=f"hand: {line}")
            s.exec_t = time.time()
            s.hand_log.append(f"(hand) {line} -> {out}")
            st["done"].append(f"(hand) {line}")
            log(f"  [{rid}] 손 보조: {line} -> {str(out)[:60]}")
    except asyncio.CancelledError:
        pass


# 학습 기록(2026-12-21): 플레이어 요청마다 실제 프롬프트·원래 답·동작 id 를 남긴다 → 클라이언트 기록과 act id 로 이어 SFT 자료
TRACE_DIR = Path(os.environ.get("TRACE_DIR", str(Path.home() / "deepdive-traces")))


def _trace_img(b64: str) -> str:
    import hashlib
    h = hashlib.sha1(b64[:200000].encode()).hexdigest()[:16]
    d = TRACE_DIR / "imgs"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{h}.jpg"
    if not f.exists():
        f.write_bytes(base64.b64decode(b64))
    return f"imgs/{h}.jpg"


def trace_player(s: Session, rid: str, rnd: int, messages: list, think: bool, prefill: str, raw: str, acts: list, heard: str) -> None:
    try:
        out = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, list):
                cc = []
                for x in c:
                    if x.get("type") == "image_url":
                        url = x["image_url"]["url"]
                        cc.append({"type": "image", "file": _trace_img(url.split(",", 1)[1]) if url.startswith("data:") else url})
                    else:
                        cc.append(x)
                out.append({"role": m["role"], "content": cc})
            else:
                out.append({"role": m["role"], "content": c})
        cur = next((x for x in s.dsteps if x["status"] == "current"), None)
        rec = {"t": round(time.time(), 3), "rid": rid, "round": rnd, "goal": s.goal, "step": (cur or {}).get("n"), "request": heard, "think": think,
               "prefill": None if think else prefill, "messages": out, "raw": raw, "acts": acts}
        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False)
        for sec in secrets_in((heard or "") + " " + (s.goal or "")):  # 학습 자료에 비밀번호가 남지 않게
            line = line.replace(sec, "****").replace(json.dumps(sec, ensure_ascii=False)[1:-1], "****")
        with (TRACE_DIR / f"player_{time.strftime('%Y%m%d')}.jsonl").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:  # noqa: BLE001
        log("  기록 오류:", repr(e)[:120])


COALESCE = os.environ.get("COALESCE", "1") == "1"  # click_ui/ctrl+a/type → set_ui 합치기 (드라이버 set_ui 가 고장이면 0)
_FIELDISH = re.compile(r"field|칸|입력|edit|box|button|버튼|combo|드롭|확인|취소", re.I)


def name_click(s: Session, cmd: str) -> str:
    """'click <설명>' 이 최근 ui 에 나온 요소 이름을 가리키면 click_ui <이름> 으로 (r18: 좌표 짐작 클릭 25번이 채팅창에 떨어짐)."""
    m = re.match(r"^(?:click|double_click)\s+(.+)$", cmd, re.S)
    if not m or not s.ui_names:
        return cmd
    target = m.group(1)
    best = ""
    for n in s.ui_names:
        if len(n) > 40:
            continue
        ok = (len(n) >= 2 and re.search(r"(?<![\w가-힣])" + re.escape(n) + r"(?![\w가-힣])", target)) or \
             (len(n) == 1 and _FIELDISH.search(target) and re.search(r"(?<![\w가-힣])" + re.escape(n) + r"(?![\w가-힣])", target))
        if ok and len(n) > len(best):
            best = n
    return f"click_ui {best}" if best and _FIELDISH.search(target + " " + best) else cmd


async def coalesce_fill(source, s: Session | None = None):
    """click_ui <칸> / key ctrl+a / type "<값>" 세 줄을 set_ui <칸> = <값> 한 줄로 합친다 (드라이버 한 번 왕복).
    모델이 set_ui 를 알아도 세 줄로 쓰는 버릇이 있어(r16·r17 set_ui 0번) 중계기에서 합침."""
    held: list[str] = []
    async for cmd in source:
        if s is not None:
            cmd = name_click(s, cmd)
        if not held:
            if re.match(r"^click_ui\s+\S", cmd) and "\n" not in cmd:
                held = [cmd]
                continue
            yield cmd
            continue
        if len(held) == 1 and cmd.strip().lower() == "key ctrl+a":
            held.append(cmd)
            continue
        m = re.match(r'^type\s+"?(.*?)"?\s*$', cmd, re.S)
        if len(held) == 2 and m and "\n" not in m.group(1):
            yield f"set_ui {held[0].split(None, 1)[1].strip()} = {m.group(1)}"
            held = []
            continue
        for h in held:
            yield h
        held = []
        if re.match(r"^click_ui\s+\S", cmd) and "\n" not in cmd:
            held = [cmd]
            continue
        yield cmd
    for h in held:
        yield h


async def run_fast(s: Session, rid: str, heard: str, st: dict, pre=None) -> None:
    """빠른 길: 줄 하나가 완성되면 바로 실행. 첫 차례는 생각 없이, 막히면(동작 실패·같은 화면) 다음 차례부터 생각을 켠다."""
    messages: list = first_messages(s, heard, st["notes"])
    s.pin = None  # 첫 차례만 고정 화면, 그다음은 새 화면
    s.exec_t = time.time()
    s.hand_log.clear()
    hand_task = asyncio.create_task(hand_assist(s, rid, st)) if HAND_ASSIST else None
    try:
        await _run_fast_rounds(s, rid, heard, st, pre, messages)
    finally:
        if hand_task:
            hand_task.cancel()


async def _run_fast_rounds(s: Session, rid: str, heard: str, st: dict, pre, messages: list) -> None:
    last_seq = s.newest().seq if s.newest() else 0
    long_job = bool(LONG_RE.search(heard))
    if auto_skills(heard):
        st["t0_cap"] = 180.0  # CAD 처럼 명령 여러 개가 이어지는 앱 일은 45초로 자르지 않음
    if s.director is not None:
        st["t0_cap"] = 1500.0  # 감독의 반복(루프) 지시는 길다 — 실패·끝에서만 돌려줌
    think = False
    seen: dict = {}
    for rnd in range(LONG_ROUNDS if (long_job or s.director is not None) else MAX_ROUNDS):
        if time.time() - st["t0"] > (LONG_SECONDS if long_job else st.get("t0_cap", MAX_SECONDS)):
            if s.director is None:
                await s.send(t="act", id=rid, line='say "시간이 너무 걸려서 여기서 멈출게요"')
            else:
                log(f"  [{rid}] 시간 한도 → 감독에게 넘김")  # 감독 모드: 말로 멈추지 않고 감독이 이어서 지시
            return
        t_plan = time.time()
        save_debug_frame(s, rid, rnd)
        lines: list[str] = []
        results: list[str] = []
        flow = None
        stuck = False
        pf = "-"
        if st.pop("want_python", False):
            pf, think = "- python\n", False  # "python 으로 확인할게요" 만 되풀이하던 것: 파이썬 블록을 바로 쓰게 앞을 채움
        raw_out: list = []
        msgs_sent = trimmed(messages)
        act0 = len(s.act_log)
        source = pre if (pre is not None and rnd == 0) else stream_lines(msgs_sent, think, pf, raw_out)
        if COALESCE:
            source = coalesce_fill(source, s)
        if pre is not None and rnd == 0:
            st["timing"]["spec_hit"] = 1
        async for cmd in source:
            st["timing"].setdefault("first_line", time.time() - st["t0"])
            lines.append(cmd)
            key = cmd.splitlines()[0]
            if not key.startswith(("look", "done", "say", "wait", "note")):  # 보기·말하기는 사이에 끼어도 되풀이로 셈
                seen["streak"] = seen.get("streak", 0) + 1 if seen.get("last") == key else 1
                seen["last"] = key
                seen["keys"] = (seen.get("keys", []) + [cmd])[-100:]
                cyc = cycle_times(seen["keys"])
                if cyc >= 3:  # 같은 묶음을 세 바퀴 (사무 12: 없는 PDF 형식을 고르는 저장 창을 계속 다시 엶) → 감독에게 넘김
                    log(f"  [{rid}] 같은 묶음 {cyc}바퀴 → 멈춤")
                    st["done"].append("stopped: the same series of steps was done 3 times with the same result; it does not work, "
                                      "a different method is needed")
                    if s.director is None:
                        await s.send(t="act", id=rid, line='say "같은 순서를 세 번 해도 안 돼서 멈췄어요"')
                    return
                st["cycle"] = cyc
            if seen.get("streak", 0) >= 3 and not key.startswith(("look", "done", "say", "wait", "note")):
                await s.send(t="act", id=rid, line='say "같은 동작을 되풀이해서 멈췄어요"')
                return
            s.exec_t = time.time()
            result, f = await do_cmd(s, rid, cmd, st)
            s.exec_t = time.time()
            st["timing"].setdefault("first_act", time.time() - st["t0"])
            if any(not n.startswith(CONT) for n in s.live_notes):  # 감독이 작동 중에 끼어듦 → 지금 흐름을 끊고(실행한 것은 유지) 다음 차례에 반영
                # 같은 지시의 이어지는 마디(CONT)는 끼어들기가 아님: 앞 마디를 다 한 뒤 차례로 (사무 11: 'key enter' 마디가 앞질러 글자 모양 창을 닫음)
                flow = "redirect"
                log(f"  [{rid}] {key[:120]} -> (끼어듦) {str(result).splitlines()[0][:100] if result else ''}")
                results.append(f"{key[:80]} -> {str(result)[:200]}")
                break
            log(f"  [{rid}] {key[:120]} -> {str(result).splitlines()[0][:100] if result else ''}")
            results.append(f"{key[:80]} -> {str(result)[:RESULT_CHARS]}")
            if re.search(r"could not find|failed|not found|error", str(result), re.I):
                stuck = True
            if f in ("done", "look"):
                flow = f
                break
        st["timing"][f"round{rnd + 1}"] = time.time() - t_plan
        trace_player(s, rid, rnd, msgs_sent, think, pf, raw_out[0] if raw_out else "\n".join("- " + l for l in lines),
                     s.act_log[act0:], heard)
        if len(s.act_log) > 5000:
            del s.act_log[:2500]
        if not lines:
            if not think:
                think = True  # 생각 없이 아무것도 못 냄 → 생각 켜고 다시
                continue
            await do_cmd(s, rid, 'say "무엇을 하면 될지 잘 모르겠어요. 다시 말해 주세요."', st)
            return
        if s.dir_streaming and not s.live_notes:  # 감독이 아직 지시를 쓰는 중: 다음 마디가 올 때까지 기다림(끝내지 않음)
            tw0 = time.time()
            while s.dir_streaming and not s.live_notes and time.time() - tw0 < 15:
                await asyncio.sleep(0.1)
            if s.live_notes:
                flow = "redirect"
        if flow == "done" and not s.live_notes:
            return
        talk_only = flow is None and all(l.startswith(("say", "watch", "unwatch", "mark", "clear", "note")) for l in lines)
        if talk_only and not long_job and not s.live_notes:
            announce = all(re.search(r"(게요|겠습니다|할게|볼게)\W*\"?$", l) for l in lines if l.startswith("say"))
            if (rnd == 0 and not announce) or st.get("talk_nudge"):
                return  # 첫 차례에 말만 = 대답으로 끝 / 이미 한 번 밀었는데 또 말만 ("~할게요" 예고만 한 건 계속)
            # 중간 차례에 "~할게요" 만 말하고 멈춤(실사용 10:59 유튜브 검색): 끝내지 말고 한 번 더, 생각 켜고
            st["talk_nudge"] = True
            think = True
            if any(re.search(r"python|파이썬", l, re.I) for l in lines):
                st["want_python"] = True
            messages.append({"role": "assistant", "content": "\n".join("- " + l for l in lines)})
            messages.append({"role": "user", "content": "You only said what you will do. Now write the command lines that do it "
                                                        "(click, type, key ...), then done."})
            continue
        ch = getattr(pre, "chain", None) if rnd == 0 else None
        if ch is not None and (ch.get("msgs_tail") or ch.get("msgs")):
            # 미리 만든 마디 대화를 그대로 이어 씀(캐시 재사용): 마디 줄은 이미 들어 있고 남은 부분 줄만 붙임
            messages = list(ch.get("msgs_tail") or ch["msgs"])
            tail_lines = ch["tail"]["lines"] if ch.get("msgs_tail") else lines
            messages.append({"role": "assistant", "content": "\n".join("- " + l for l in tail_lines) or "- note \"ok\""})
        else:
            messages.append({"role": "assistant", "content": "\n".join("- " + l for l in lines)})
        tw = time.time()
        if flow != "redirect":
            await wait_change(s, last_seq)
        st["timing"][f"wait{rnd + 1}"] = time.time() - tw
        new_seq = s.newest().seq if s.newest() else last_seq
        if new_seq == last_seq:
            stuck = True
        last_seq = new_seq
        think = think or stuck  # 막히면 생각 켬
        st["stuck_n"] = st.get("stuck_n", 0) + 1 if stuck else 0
        hint = ("\nThis approach has not worked for 2 turns in a row. Use a different method this time "
                "(for example ui to read exact elements, or python to do it directly).") if st["stuck_n"] >= 2 else ""
        if st.get("cycle", 1) >= 2:
            hint += ("\nYou have done exactly the same series of steps twice and the result was the same. It does not work. "
                     "Read the screen for what is really there (is the item you want in the list at all?) and use another way.")
            think = True
        if s.live_notes:
            more = [n[len(CONT):] for n in s.live_notes if n.startswith(CONT)]
            said = [n for n in s.live_notes if not n.startswith(CONT)]
            notes_now = " / ".join(more + said)
            s.live_notes.clear()
            if more:
                hint += ("\nTHE REST OF THE SAME INSTRUCTION (finish what came before it first, then do these in this order, "
                         "leaving out nothing): " + " / ".join(more))
            if said:
                hint += f"\nYOUR SUPERVISOR JUST SAID (live, follow it now, it overrides your plan): {' / '.join(said)}"
            think = False
            log(f"  [{rid}] 감독 끼어듦 반영: {notes_now[:100]}")
        if s.hand_log:
            hint += "\nYour fast hand did meanwhile: " + "; ".join(s.hand_log[-4:])
            s.hand_log.clear()
        nf = s.clip()[-1:]
        small = [Frame(f.seq, f.ts, small_jpeg(f.jpeg_b64), f.w, f.h) for f in nf]
        seen_imgs = []
        for b64 in s.see_images[-2:]:  # see 로 연 그림 파일(도면 등)은 원래 크기로
            seen_imgs += [{"type": "text", "text": "Image file you asked to see:"},
                          {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}}]
        s.see_images.clear()
        messages.append({"role": "user", "content": seen_imgs + frames_msg(small, "Screen now:")
                         + [{"type": "text", "text": "Already done in this request (never retype these): "
                             + "; ".join(d.splitlines()[0][:60] for d in st["done"][-25:]) + "\nResults:\n" + "\n".join(results[-8:]) + hint
                             + "\nContinue with command lines only (done when complete)."}]})
        strip_old_images(messages, keep_last=1)


async def run_native(s: Session, rid: str, heard: str, st: dict) -> None:
    """도구 호출 방식: 요청 하나를 정식 대화로 이어 간다 (도구 호출 → 결과 → 새 화면 → 다음)."""
    system = SYSTEM_NATIVE.format(app=s.app or "unknown", app_key=app_key(s.app), skills=skill_index())
    content = build_content(s, s.clip(), None, heard, [], st["notes"], [])
    messages: list = [{"role": "system", "content": system}, {"role": "user", "content": content}]
    seen: dict = {}
    last_seq = s.newest().seq if s.newest() else 0
    long_job = bool(LONG_RE.search(heard))
    for rnd in range(LONG_ROUNDS if long_job else MAX_ROUNDS):
        if time.time() - st["t0"] > (LONG_SECONDS if long_job else MAX_SECONDS):
            await s.send(t="act", id=rid, line='say "시간이 너무 걸려서 여기서 멈출게요"')
            return
        t_plan = time.time()
        save_debug_frame(s, rid, rnd)
        r = await http.post(PLANNER_URL, json={
            "model": PLANNER_MODEL, "temperature": 0, "max_tokens": MAX_TOKENS, "tools": TOOLS,
            "chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": PLANNER_EFFORT, "messages": trimmed(messages)})
        if r.status_code != 200:
            raise RuntimeError(f"planner {r.status_code}: {r.text[:300]}")
        msg = r.json()["choices"][0]["message"]
        st["timing"].setdefault("first_line", time.time() - st["t0"])
        calls = msg.get("tool_calls") or []
        text = (msg.get("content") or "").strip()
        if not calls:
            if long_job and st.get("nudges", 0) < 3:
                # 게임 중 글만 내고 멈추면 끝내지 말고 이어 가게 한 번 더 민다 (연달아 3번까지)
                st["nudges"] = st.get("nudges", 0) + 1
                if text:
                    await do_cmd(s, rid, f'say "{text[:200]}"', st)
                await wait_change(s, last_seq)
                last_seq = s.newest().seq if s.newest() else last_seq
                messages.append({"role": "assistant", "content": text or "(no action)"})
                messages.append({"role": "user", "content": frames_msg(s.clip()[-1:], "Screen now:")
                                 + [{"type": "text", "text": "Keep playing with the tools (click, drag, wait, look). "
                                     "Call done only when the game is over or the user said stop."}]})
                continue
            if text:
                await do_cmd(s, rid, f'say "{text[:200]}"', st)
            elif not any(d.startswith(("say", "click", "double_click", "type", "key", "open", "python")) for d in st["done"]):
                await do_cmd(s, rid, 'say "무엇을 하면 될지 잘 모르겠어요. 다시 말해 주세요."', st)
            return
        st["nudges"] = 0
        messages.append({"role": "assistant", "content": text or None, "tool_calls": calls})
        flow = None
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            cmd = tool_to_cmd(name, args if isinstance(args, dict) else {})
            key = f"{name}:{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
            # 같은 동작이 '연달아' 3번이면 막힘 (게임처럼 긴 일은 같은 동작을 턴마다 되풀이하므로 전체 횟수로 세지 않음)
            seen["streak"] = seen.get("streak", 0) + 1 if seen.get("last") == key else 1
            seen["last"] = key
            if seen["streak"] >= 3 and name not in ("look", "done", "say", "wait"):
                if long_job:
                    # 게임: 전투 중처럼 할 게 없을 때 같은 걸 되풀이함 (실사용 22:06: 같은 watch 3번 → 멈춤).
                    # 끝내지 말고 5초 기다렸다가 새 화면으로 다시 판단하게 함 (전체 시간 한도는 LONG_SECONDS)
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "content": "skipped: you did this 3 times in a row. Waited 5 s instead; look at the new "
                                                "screen and do the next real step (in combat just wait 5)."})
                    seen["streak"], seen["last"] = 0, None
                    await asyncio.sleep(5)
                    flow = flow or "look"
                    continue
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": "skipped: repeated 3 times"})
                await s.send(t="act", id=rid, line='say "같은 동작을 되풀이해서 멈췄어요"')
                return
            if flow == "done":
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": "skipped"})
                continue
            result, f = await do_cmd(s, rid, cmd, st) if cmd else ("unknown tool", None)
            log(f"  [{rid}] {cmd.splitlines()[0][:120] if cmd else name} -> {str(result).splitlines()[0][:100] if result else ''}")
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": result})
            if f == "done":
                flow = "done"
            elif f == "look" and flow is None:
                flow = "look"
        st["timing"][f"round{rnd + 1}"] = time.time() - t_plan
        if flow == "done":
            if not any(d.startswith(("say", "click", "double_click", "type", "key", "open", "python", "scroll")) for d in st["done"]):
                learned = any(d.startswith("learn") for d in st["done"])
                await do_cmd(s, rid, 'say "기억했어요."' if learned else 'say "했어요."', st)
            return
        names = [c["function"]["name"] for c in calls]
        # 게임 중 보기만 하는 차례(메모·기다림·보기)가 이어지면 행동하라고 민다 (실사용 22:12: 메모만 13번, 아무것도 안 삼)
        st["observe"] = st.get("observe", 0) + 1 if all(n in ("note", "wait", "look", "say", "skill", "ui") for n in names) else 0
        # 말만 하고 끝을 안 부른 경우는 끝. 단 note(메모)만 쓴 차례는 다음 걸음 준비라 계속한다
        # (실사용 2026-12-18 22:03: 전장 요령 1단계 '판을 읽고 note' 뒤에 아무 말 없이 끝나 플레이를 안 함).
        # 게임 같은 긴 일은 말만 한 차례에도 끝내지 않음 (턴마다 한 줄 말하고 이어 감)
        if not long_job and all(n in ("say", "watch", "unwatch", "mark", "clear_marks") for n in names):
            return
        await wait_change(s, last_seq)
        last_seq = s.newest().seq if s.newest() else last_seq
        strip_old_images(messages, keep_last=1)
        notes = ("\nYour notes: " + " | ".join(st["notes"])) if st["notes"] else ""
        messages.append({"role": "user", "content": frames_msg(s.frames[-st["look_n"]:] if st.get("look_n", 1) > 1 else s.clip()[-min(2, CLIP_FRAMES):], "Screen after your actions:" + notes)
                         + [{"type": "text", "text": "Continue with the tools. Call done when the request is complete."
                             + (f" You have only watched and written notes for {st['observe']} turns. If the screen allows an action "
                                "(e.g. a game timer is running and you have gold), ACT NOW with click or drag; do not write another note."
                                if long_job and st.get("observe", 0) >= 2 else "")}]})
        st["look_n"] = 1


async def run_request(s: Session, rid: str, wav_b64: str | None, typed: str | None = None) -> None:
    t0 = time.time()
    timing: dict[str, float] = {}
    text = typed  # 글자로 준 지시 (시험·키보드 입력)
    if text is None and HEAR in ("whisper", "minicpm"):  # minicpm 이 끊겼을 때 PC 가 보낸 말 조각
        text = await transcribe(wav_b64)
        timing["stt"] = time.time() - t0
        await s.send(t="heard", id=rid, text=text)
        if text and not looks_like_request(text) and not STOP_RE.match(text):
            log(f"  (지시 아님으로 무시: {text!r})")
            await s.send(t="end", id=rid, took=time.time() - t0, timing=timing, ignored=True)
            return
        if not text:
            await s.send(t="end", id=rid, took=time.time() - t0, timing=timing)
            return
    heard = text or ""
    if CONTINUE_RE.match(heard.strip()) and s.history:
        # "계속해 줘" 만 오면 앞 지시를 잊고 "무엇을 할까요?" 로 빠짐(실사용 CAD): 앞 지시를 이어 가는 지시로 바꿈
        prev = s.history[-1]
        heard = f"{prev['req']} (계속: 앞에서 하던 이 일을 이어서 끝까지. 이미 한 것: {'; '.join(prev['steps'][-8:]) or '없음'})"
    done: list[str] = []
    s.busy, s.current = True, {"req": heard, "steps": done, "rid": rid}
    if TOOL_MODE == "native" and heard:
        st = {"done": done, "timing": timing, "notes": [], "t0": t0, "heard": heard}
        try:
            cancel_warm(s)
            if FAST:
                pre = await take_spec(s, heard) if typed is not None else None
                await run_fast(s, rid, heard, st, pre)
            else:
                await run_native(s, rid, heard, st)
        finally:
            s.history = (s.history + [{"req": heard, "steps": done, "rid": rid}])[-5:]
            s.busy, s.current, s.interrupted = False, {}, {}
            if s.warm_after:  # 일하는 중에 채팅칸을 눌렀음: 끝난 지금 화면으로 고정·미리 읽기
                s.warm_after = False
                s.pin = s.newest()
                schedule_warm(s, None, delay=0.0)
            took = time.time() - t0
            log(f"[{rid}] {heard!r} -> {len(done)} steps ({took:.2f}s) {json.dumps({k: round(v, 2) for k, v in timing.items()})}")
            await s.send(t="end", id=rid, took=round(took, 2), heard=heard, done=done,
                         timing={k: round(v, 2) for k, v in timing.items()})
        return
    notes: list[str] = []
    results: list[str] = []
    last_seq = s.newest().seq if s.newest() else 0
    finished = False
    idle = 0
    seen_results = {"n": 0}

    def results_changed(res, _rnd):
        ch = len(res) != seen_results["n"]
        seen_results["n"] = len(res)
        return ch

    for rnd in range(MAX_ROUNDS):
        if time.time() - t0 > MAX_SECONDS:
            await s.send(t="act", id=rid, line='say "시간이 너무 걸려서 여기서 멈출게요"')
            break
        clip = s.clip()
        if not clip:
            await s.send(t="act", id=rid, line='say "화면이 아직 안 들어왔어요"')
            break
        use_audio = HEAR == "omni" and rnd == 0 and wav_b64 is not None and typed is None  # 두 번째 차례부터는 알아들은 글자로
        system = SYSTEM_NATIVE.format(app=s.app or "unknown", app_key=app_key(s.app), skills=skill_index()) \
            if TOOL_MODE == "native" else SYSTEM.format(app=s.app or "unknown", app_key=app_key(s.app), how=" and the user's Korean request as audio" if use_audio else "",
                               heard=HEARD_LINE if use_audio else "", skills=skill_index())
        content = build_content(s, clip, wav_b64 if use_audio else None, None if use_audio else heard,
                                done, notes, results)
        t_plan = time.time()
        again = False
        acted = len(done)
        planner = plan_native(content, system) if TOOL_MODE == "native" else plan_commands(content, system)
        async for cmd in planner:
            timing.setdefault("first_line", time.time() - t0)
            parts = re.split(r"[ \n]", cmd, maxsplit=1)
            head, rest = parts[0].lower().rstrip(":"), (parts[1] if len(parts) > 1 else "")
            if head == "heard":
                heard = rest.strip() or cmd.split(":", 1)[-1].strip()
                s.current["req"] = heard
                await s.send(t="heard", id=rid, text=heard)
                if STOP_RE.match(heard):
                    finished = True
                    break
                continue
            if head == "done":
                finished = True
                break
            if head == "look":
                again = True
                break
            if head in ("click", "double_click"):
                target = rest.strip() or heard
                t1 = time.time()
                pt = await locate(s.newest(), target)
                timing.setdefault("first_locate", time.time() - t1)
                if not pt:
                    results.append(f"click failed: could not find '{target}' on the current screen")
                    done.append(f"{cmd}  -> not found")
                    again = True
                    break
                await ask_pc(s, rid, f"{head} {pt[0]} {pt[1]}", target=cmd)
                timing.setdefault("first_act", time.time() - t0)
                done.append(cmd)
            elif head in ("type", "key", "scroll", "say", "wait"):
                if head == "wait":
                    await asyncio.sleep(min(10.0, float(re.sub(r"[^\d.]", "", rest) or 1)))
                else:
                    await ask_pc(s, rid, cmd, target=cmd)
                    timing.setdefault("first_act", time.time() - t0)
                done.append(cmd)
            elif head == "mark":
                pt = await locate(s.newest(), rest.strip() or heard)
                if pt:
                    await ask_pc(s, rid, f"mark circle {pt[0]} {pt[1]}", target=cmd)
                    done.append(cmd)
                else:
                    results.append(f"mark failed: could not find '{rest.strip()}'")
            elif head == "clear":
                await ask_pc(s, rid, "clear", target=cmd)
            elif head == "confirm":
                ans = await ask_pc(s, rid, cmd, target=cmd)
                done.append(f"{cmd} -> {ans}")
                if ans.strip() == "cancel":
                    await s.send(t="act", id=rid, line='say "취소했어요"')
                    finished = True
                    break
            elif head == "watch":
                cond, _, then = rest.partition("=>")
                if cond.strip() and then.strip():
                    s.watches = (s.watches + [{"cond": cond.strip().strip('"'), "then": then.strip().strip('"')}])[-8:]
                    log(f"  감시 시작: {cond.strip()} => {then.strip()}")
                    await s.send(t="watch", watches=[w["cond"] for w in s.watches])
                done.append(cmd)
            elif head == "unwatch":
                s.watches = []
                await s.send(t="watch", watches=[])
                done.append(cmd)
            elif head == "note":
                notes.append(rest.strip().strip('"'))
                notes[:] = notes[-12:]
            elif head in PC_CMDS:
                out = await ask_pc(s, rid, cmd, target=cmd)
                label = {"ui": "UI elements", "python": "python output", "open": "open"}[head]
                results.append(f"[{label}]\n" + clip_text(out))
                done.append(cmd.split("\n", 1)[0] + (" (code ran)" if head == "python" else ""))
                if head != "open":
                    again = True  # 결과를 보고 이어서
                    break
            elif head == "skill":
                results.append(f"[skill {rest.strip()}]\n" + clip_text(read_skill(rest.strip())))
                done.append(cmd)
                again = True
                break
            elif head == "learn":
                first, _, body = cmd.partition("\n")
                results.append("[learn] " + save_skill(first.split(" ", 1)[1] if " " in first else "", body))
                done.append(first)
                again = True  # 배운 뒤 그 자리에서 바로 다시 하게
                break
            else:
                log("  (모르는 줄)", cmd[:120])
                continue
            last_seq = s.newest().seq if s.newest() else last_seq  # 이 뒤에 온 화면 = 동작 결과
        timing[f"round{rnd + 1}"] = time.time() - t_plan
        if finished or not again:
            break
        if len(done) == acted and not results_changed(results, rnd):
            idle += 1
            if idle >= 2:  # 아무것도 안 하고 다시 보기만 두 번 = 막힘
                await s.send(t="act", id=rid, line='say "더 할 일을 못 찾아서 멈췄어요"')
                break
        else:
            idle = 0
        await wait_change(s, last_seq)
        last_seq = s.newest().seq if s.newest() else last_seq
    if heard:
        s.history = (s.history + [{"req": heard, "steps": done, "rid": rid}])[-5:]
    s.busy, s.current, s.interrupted = False, {}, {}
    took = time.time() - t0
    log(f"[{rid}] {heard!r} -> {len(done)} steps ({took:.2f}s) {json.dumps({k: round(v, 2) for k, v in timing.items()})}")
    await s.send(t="end", id=rid, took=round(took, 2), heard=heard, done=done,
                 timing={k: round(v, 2) for k, v in timing.items()})


# ── 감독 모드(2026-12-21 사용자 제안) ───────────────────────────────────────────
# "목표: …" 로 시작하는 채팅 = 긴 일. 감독(Muse, 생각 켬)이 목표·계획을 쥐고, 화면을 보며 딥다이브에게 짧은 지시를
# 하나씩 채팅으로 보낸다. 딥다이브는 짧은 지시를 빠르게 해냄(빠른 길). 사용자는 언제든 끼어들거나 "그만".
GOAL_RE = re.compile(r"^\s*(목표|goal)\s*[:：]\s*(.+)$", re.I | re.S)
DIRECTOR_EFFORT = os.environ.get("DIRECTOR_EFFORT", "low")
DIRECTOR_STEPS = int(os.environ.get("DIRECTOR_STEPS", "40"))
DIRECTOR_SECONDS = float(os.environ.get("DIRECTOR_SECONDS", "5400"))  # 긴 3D 과제(벽 19개)도 끝까지 (r14·r15 가 1800초에 감독 스스로 끝남)
# 감독 머리: Muse 의 두 번째 자리(id_slot 1). GPU1 Qwen4 는 화면 메뉴를 지어내고 중국어가 섞여 탈락(13:40 CAD 시험)
DIRECTOR_URL = os.environ.get("DIRECTOR_URL", PLANNER_URL)
DIRECTOR_MODEL = os.environ.get("DIRECTOR_MODEL", PLANNER_MODEL)
DIRECTOR_SLOT = int(os.environ.get("DIRECTOR_SLOT", "1"))
DIRECTOR_TICK = float(os.environ.get("DIRECTOR_TICK", "2.0"))
DIRECTOR_COOLDOWN = float(os.environ.get("DIRECTOR_COOLDOWN", "12"))
DIRECTOR_TICK_BUSY = float(os.environ.get("DIRECTOR_TICK_BUSY", "12"))
PIPELINE = os.environ.get("PIPELINE", "1") == "1"  # 감독 지시를 마디별로 먼저 실행  # 딥다이브가 일하는 동안 이만큼마다 화면을 다시 봄
DIRECTOR_SYS = """You supervise 딥다이브, a fast computer agent on the user's Windows PC, like a person sitting next to it and typing
instructions into its chat. 딥다이브 is excellent at SHORT instructions (one or two steps: open an app, type this, click that,
run a command, save, look at an image file with see <path>) but loses track in long tasks. You hold the long goal and keep watching.
You are called again and again, also WHILE 딥다이브 is still working on your last instruction. Each time you get the goal, your plan,
the instruction 딥다이브 is doing (or just finished) with its steps so far, and the current screen. Decide:
- "after": the next short instruction, to start as soon as the current one finishes (prepare it early so there is no pause).
- "now": a LIVE correction or addition while 딥다이브 is working (like typing into its chat mid-task): it keeps what is already
  done and follows your words from its next command on. Use it whenever you see it going wrong, missing something, or when you can
  already add the next part so it never pauses.
- "wait": nothing new yet (it is working fine; let it finish).
Instructions: Korean, one or two concrete steps with exact values (paths, numbers, coordinates, command words). Prefer typed
commands, shortcuts and python over fiddly mouse work. If something did not work, give a different method, never the same again.
Name only menus, buttons and shortcuts that you can see on the screen or that a skill below names; do not guess UI names.
Keep facts (dimensions, progress) in your plan, not in other apps' windows. Take every number from the drawing and your plan; never change or invent numbers. Do not give an instruction that was just carried out again.
A dialog 딥다이브 opened itself and is filling in now (format, save, find/replace: see its steps) is its work, not a blocker: leave it alone.
If some OTHER dialog, popup or overlay is visible in the screenshot while 딥다이브 keeps working past it, interject once ("now"):
"먼저 이 창부터 닫아: <what it says> → <safe way: esc / enter / 취소 / 나중에>". Never tell it to pick an option that loses work
(저장 안 함, 버리기, 삭제, Discard); if only such options exist, decide yourself with the goal in mind or report it.
Never accept "did X" without evidence (what ui, the screen or python showed). Do not move to the next phase (e.g. export) until
the evidence for the previous phase is there; if it is missing, ask 딥다이브 to check it (ui / python) first.
Logins: if the goal gives the id/password, tell 딥다이브 to type them and press login, then verify; never repeat the password in your
say text (write ****). Passwords/PINs/OTPs not given in the goal, and CAPTCHAs, are handed off to the user (handoff).
When 딥다이브 reports that a check passed ("확인됐어요", "보입니다", a ui line showing the title), accept that as the evidence for that
step and move on to the next step; never ask for the same check again.
For a QUESTION goal (tell me / 말해 줘 / 알려 줘): as soon as 딥다이브 has said the answer to the user (a say line with the answer),
the goal is done: reply status "done". Never ask it to report or say the same answer again.
Status "done" only when every item of your plan's checklist is [x] and you can see it on the screen, and when the goal asks for a
file, only after 딥다이브 has checked with python that the file exists.
RECIPES: when a skill below gives exact command lines for a step (e.g. set_ui <field> = <value>, click_ui <name>, ui 기록 마커), copy those
lines into your instruction exactly, with the values filled in, and repeat its don'ts (e.g. "no full ui, no ctrl+z") — do not rephrase
them into other, longer steps. 딥다이브 follows your instruction text more than the skill.
LOOPS: for many repeated items (walls, rows, files), give ONE loop instruction that covers the whole range ("pieces 3 to 18 from the
computed list: for each … verify …, go on without handing back; hand back only on a failed check or at the end") instead of one
instruction per item. Then just watch the checklist and interject on errors.
SPEED: when a skill below gives the exact commands, give 딥다이브 ONE instruction that contains the whole command block
(all walls in one go, typed as one multi-line type), instead of splitting into many small instructions.
Look at a whole image file (see) once; close-ups of its parts (see <path> x0 y0 x1 y1) are for reading small text and corners.
Once a number is read and checked, do not ask for it again. You see drawings only shrunk, so do NOT tell 딥다이브 the shape of the outline or
which parts are building; tell it to read that from close-ups, sheet by sheet, and to report the cells. If it wrote "need check", "unclear" or
"ambiguous" about something, the next step is a close-up of exactly that, not building. When a skill below names a ready helper or PLAN STEPS,
make those your plan and never write the calculation or its contents yourself. Notes go into note or a python-written file, never into Notepad.
To switch to an app that is already running, tell 딥다이브 "focus <app name>" (not alt+tab, not a search box).
Use exactly the app the goal names (e.g. SolidCraft when the goal says SolidCraft); never a similar app or a browser tab.
For reading web text, files and data, or for checking results, tell 딥다이브 to use its own python command (it runs code and gets
the output back); do not make it type code into a terminal window. But anything the goal asks to CREATE IN AN APP (drawings, models,
documents) is done in that app ON SCREEN, step by step, because the user wants to watch it; code paths only after the on-screen way
has failed twice. Interrupt ("now") only when the screen shows the current step failing or going
the wrong way; while 딥다이브 is typing a command block you gave, let it finish.
PLAN AS A CHECKLIST: at the start write numbered steps, each with a DONE condition that can be checked with evidence
(e.g. "python output lists 19 pieces", "ui 바디 shows 5 bodies", "python shows the file exists, size > 0"). Repeated steps may be one
line with a range ("2-20"). Mark a step "done" ONLY together with "evidence": what 딥다이브's ui/python/screen actually showed that meets
its done condition. Never redo done steps; on failure retry or re-plan only the current step; you may change pending steps.
NEVER IDLE (optimistic): when 딥다이브 reports a step finished but the evidence is not in yet, mark that step "checking" and give the
NEXT step right away ("after"); verify the checking step from the next observations. If its check fails, interrupt ("now") to redo it.
At most ONE step may be "checking" at a time. Irreversible steps (save, export, delete, overwrite, send) only when every earlier step
is done with evidence.
Reply with JSON only, "next" first:
{"next": "short Korean instruction or empty", "when": "after" | "now" | "wait", "status": "working" | "done" | "stuck",
 "steps": [{"n": "1", "text": "...", "done_when": "...", "status": "done" | "checking" | "current" | "pending", "evidence": "required when done"}],
 "facts": "key facts (dimensions etc.)", "say": "short Korean note for the user or empty"}"""


async def _director_call(s: Session, content: list, on_next_partial, think: bool = False) -> dict | None:
    """감독 머리에 묻고 흘려 받는다. "next" 글이 나오는 대로 on_next_partial(글) — 딥다이브가 사람이 치는 글처럼 미리 생각."""
    msgs = [{"role": "system", "content": DIRECTOR_SYS}, {"role": "user", "content": content}]
    prefix = ""
    if not think:  # 처음 계획 때만 생각. 그 뒤는 답 앞을 '{"next": "' 로 채워 생각을 건너뛰고 지시부터 바로 흘림
        prefix = '{"next": "'
        msgs.append({"role": "assistant", "content": prefix, "recipient": "user"})
    body = {"model": DIRECTOR_MODEL, "temperature": 0.2, "max_tokens": 3000, "stream": True, "cache_prompt": True,
            "reasoning_effort": DIRECTOR_EFFORT, "messages": msgs}
    if DIRECTOR_SLOT >= 0:
        body["id_slot"] = DIRECTOR_SLOT
    buf, last_partial = prefix, ""
    async with http.stream("POST", DIRECTOR_URL, json=body) as r:
        async for raw in r.aiter_lines():
            if not raw.startswith("data:"):
                continue
            data = raw[5:].strip()
            if data == "[DONE]":
                break
            try:
                d = json.loads(data)["choices"][0]["delta"]
            except (ValueError, KeyError, IndexError):
                continue
            buf += d.get("content") or ""
            m = re.search(r'"next"\s*:\s*"((?:[^"\\]|\\.)*)', buf)
            if m and m.group(1) != last_partial:
                last_partial = m.group(1)
                on_next_partial(last_partial, '"when"' in buf or m.end() < len(buf) and buf[m.end():m.end() + 1] == '"')
    m = re.search(r"\{.*\}", buf, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


# 머리→서브머리→몸통 파이프라인(사용자 12-21 밤): 감독이 지시를 쓰는 동안 끝난 마디를 바로 실행하고,
# 다음 마디는 실시간 메모로 이어 붙인다. 저장·내보내기·삭제·확인 같은 마디는 최종 글이 나올 때까지 보류.
_DIR_SPLIT = re.compile(r"\s*(?:→|->|;|\n|,\s*(?:그\s*)?다음(?:에)?|그\s*다음(?:에)?|그리고)\s*")
_UNSAFE = re.compile(r"저장|save|export|내보내|삭제|delete|discard|버리|확인\s*버튼|confirm|덮어|overwrite|alt\+y", re.I)


_DIR_KO = re.compile(r"(한\s*뒤에?|한\s*다음에?|한\s*후에?|하고|고서|해서|열고|닫고|누르고)\s*,?\s+")


def dir_clauses(text: str) -> list[str]:
    """감독 지시를 마디로: → ; 줄바꿈 그리고/그 다음, 쉼표, '~한 뒤/~하고/~후'."""
    out = []
    for p in _DIR_SPLIT.split(text or ""):
        for q in [p]:  # 쉼표는 '~한 뒤,' 같은 이음말 뒤에서만 자름(길이 16000, 너비 200 … 은 한 마디)
            for r in _DIR_KO.sub(lambda m: m.group(1) + "\x00", q).split("\x00"):  # 이음말은 앞 마디에 남김
                r = r.strip(" ,")
                if r:
                    out.append(r)
    return out


def merge_steps(old: list, new, notes: list) -> list:
    """감독의 단계표 갱신: 증거 없는 '완료'는 받지 않고, 완료된 단계는 되돌리지 않는다(깨졌다는 증거가 있을 때만)."""
    if not isinstance(new, list) or not new:
        return old
    prev = {str(x.get("n")): x for x in old}
    out = []
    for st in new:
        if not isinstance(st, dict):
            continue
        n = str(st.get("n") or len(out) + 1)
        o = prev.get(n, {})
        cur = {"n": n, "text": str(st.get("text") or o.get("text") or "")[:200],
               "done_when": str(st.get("done_when") or o.get("done_when") or "")[:200],
               "status": str(st.get("status") or "pending"), "evidence": str(st.get("evidence") or o.get("evidence") or "")[:300],
               "tries": int(o.get("tries", 0))}
        if o.get("status") == "done" and cur["status"] != "done" and not re.search(r"broke|깨|사라|missing|없어", cur["evidence"], re.I):
            cur["status"] = "done"  # 완료 단계는 증거 없이 되돌리지 않음
        if cur["status"] == "done" and o.get("status") != "done" and len(cur["evidence"].strip()) < 6:
            cur["status"] = "current"  # 증거 없는 완료는 거부
            notes.append(f"Step {n} cannot be marked done without evidence (what ui/python/screen showed). Get the evidence first.")
        if o.get("status") == "checking" and cur["status"] == "current":
            cur["tries"] = cur["tries"] + 1  # 재시도 = 확인 실패로 되돌아온 횟수만 (감독이 볼 때마다 세지 않음)
        cur["check_t"] = o.get("check_t")
        if cur["status"] == "checking" and o.get("status") != "checking":
            cur["check_t"] = time.time()
        if o.get("status") == "checking" and cur["status"] == "done" and o.get("check_t"):
            cur["verify_ms"] = int((time.time() - o["check_t"]) * 1000)
        if o.get("status") == "checking" and cur["status"] in ("current", "pending"):
            cur["rollback"] = int(o.get("rollback", 0)) + 1  # 낙관적으로 넘겼던 단계가 확인에 실패해 되돌아옴
        else:
            cur["rollback"] = int(o.get("rollback", 0))
        out.append(cur)
    return out


def render_steps(steps: list) -> str:
    mark = {"done": "✓", "checking": "?", "current": "▶", "pending": "·"}
    return "\n".join(f"{mark.get(x['status'], '·')} {x['n']}. {x['text']} — done when: {x['done_when']}"
                     + (f" [evidence: {x['evidence']}]" if x["status"] == "done" and x["evidence"] else "") for x in steps)


_NOT_YET = re.compile(r"(?:저장|내보내|덮어\s*쓰|삭제)[가-힣]*\s*(?:하지|지)\s*(?:마|말|않)[가-힣]*|(?:저장|내보내기?)(?:하기)?\s*전에?|"
                      r"(?:do not|don'?t|without|before)\s+(?:\w+\s+)?(?:sav|export)\w*", re.I)


def finishes(text: str) -> bool:
    """이 지시가 정말 저장·내보내기를 하라는 것인가. '아직 저장하지 마' 는 아니다 (사무 21: 그 말 때문에 확인 지시가 1분 동안 9번 막힘)."""
    return bool(re.search(r"저장|\bsave|export|내보내|덮어|overwrite|alt\+y", _NOT_YET.sub("", text), re.I))


def unfinished_before_save(steps: list) -> bool:
    """저장·내보내기 단계보다 앞에 안 끝난 단계가 있나. 저장 뒤의 '파일 확인' 단계는 세지 않는다 (사무 12: 확인 단계 때문에 저장이 14번 막힘)."""
    for x in steps:
        if x["status"] == "done":
            continue
        return not _UNSAFE.search(x.get("text", ""))
    return False


def cycle_times(keys: list) -> int:
    """끝에서부터 똑같은 동작 묶음(4~25개)이 잇달아 몇 번 되풀이됐나. 글자 입력·파이썬이 든 묶음만 셈(게임의 같은 클릭 묶음은 제외)."""
    best = 1
    for p in range(4, min(25, len(keys) // 2) + 1):
        last = keys[-p:]
        if not any(k.startswith(("type ", "python", "set_ui ", "open ")) for k in last):
            continue
        n = 1
        while len(keys) >= p * (n + 1) and keys[-p * (n + 1):-p * n] == last:
            n += 1
        best = max(best, n)
    return best


SAME_AGAIN = ("\n(That instruction is FINISHED; its results are above. If they show what the current step needs, mark the step done with "
              "them as evidence, and reply status done when all steps are done. Otherwise give a different next step.)")


def similar_start(clause: str, sent: str) -> bool:
    """먼저 실행하려는 마디가 이미 보낸 지시의 첫머리와 (조사 하나 차이까지) 같은가."""
    import difflib
    c = _norm(clause)[:30]
    return bool(c) and (c in sent or difflib.SequenceMatcher(None, c, sent[:len(c)]).ratio() >= 0.8)


GOON_RE = re.compile(r"계속|이어서|나머지|continue|remaining|the rest", re.I)  # 긴 일을 이어 가는 지시는 되풀이로 안 봄
REPEAT_NOTE = ("\n(You have now given this same instruction {n} times, so the earlier tries did not do it. Look at the screenshot: "
               "where did the click or the text actually land, and is the target above, below, left or right of it? "
               "First undo what landed in the wrong place, then use a different method.)")


def retyped(text: str, acts: list) -> list:
    """지시가 이번 목표에서 이미 친 글·이미 채운 칸을 또 시키면 그 글 목록, 아니면 []. (감독은 플레이어가 일하는 사이의 옛 화면을 보고 지시를
    미리 쓰므로 끝난 일을 다시 시키기 쉬움: 로그인 칸에 아이디 두 번, 보고서 '개요' 두 번, 바꾸기 두 번)"""
    import difflib
    lines = [a["line"] for a in acts]
    typed = [x[5:].strip().strip('"') for x in lines if x.startswith("type ")]
    fills = {_norm(x) for x in lines if x.startswith("set_ui ")}
    cmds = [x.strip() for x in re.findall(r"set_ui\s+[^/\n;]+=[^/\n;]+", text)]
    if cmds and all(_norm(x) in fills for x in cmds):
        return cmds
    if not re.search(r"입력|타이핑|\btype\b|써\s*넣|써\s*줘|\b쳐", text, re.I):
        return []
    hits = [x for x in dict.fromkeys(typed) if len(x) >= 4 and not re.fullmatch(r"[\d.,:\-/ ]+", x) and x in text.replace("\\\\", "\\")]
    if hits:
        return hits
    q = re.findall(r"""["'“‘]([^"'”’\n]{8,})["'”’]""", text)
    nums = lambda x: re.findall(r"\d+", x)  # noqa: E731  숫자가 다르면 다른 줄(표의 날짜·금액)
    return [x for x in q if any(nums(x) == nums(y) and difflib.SequenceMatcher(None, x, y).ratio() >= 0.7 for y in typed if len(y) >= 8)]


async def run_director(s: Session, goal: str) -> None:
    """감독: 딥다이브와 따로(다른 GPU) 계속 화면을 보며 다음 지시를 미리 '타이핑'해 두고, 필요하면 중간에 바꿔 끼어든다."""
    t0 = time.time()
    plan, last_done, steps, pending, seen_args = "", "(nothing yet)", 0, None, set()
    last_interject = 0.0
    pending_busy, pending_acts = False, 0
    blocked = 0
    act_at_block = 0
    cur_req = None
    goal_acts, retype_told = len(s.act_log), set()
    total_sent: dict = {}  # 같은 지시를 이 목표에서 모두 몇 번 보냈나 (sent_count 는 일이 진행되면 1 로 돌아감)
    rep_n = 0
    hist_seen = s.history[-1] if s.history else None
    gid = uuid.uuid4().hex[:6]
    log(f"감독 시작[{gid}]: {goal!r}")
    s.goal = goal
    s.dsteps = []
    sent_count: dict = {}
    sent_acts: dict = {}
    await s.send(t="director", state="start", goal=goal, gid=gid)

    early = {"sent": [], "held": False, "started": False}

    def stream_typing(partial: str, complete: bool):
        # 감독이 쓰는 중: 끝난 마디는 바로 딥다이브가 실행(첫 마디 = 새 요청, 다음 마디 = 실시간 메모)
        try:  # 흘려 받은 글은 JSON 이스케이프(\" 등) 상태 → 풀어서 비교·실행 (안 풀면 반복 막기가 안 맞음)
            partial = json.loads('"' + partial.rstrip("\\") + '"')
        except ValueError:
            partial = partial.replace('\\"', '"').replace("\\n", "\n")
        asyncio.create_task(s.send(t="director", state="typing", text=partial))
        if not PIPELINE or early["held"]:
            return
        cl = dir_clauses(partial)
        done_cl = cl if complete else cl[:-1]
        for c in done_cl[len(early["sent"]):]:
            if _UNSAFE.search(c):
                early["held"] = True  # 저장·확인류는 최종 글까지 보류
                return
            if not early["started"]:
                if s.busy or not s.queue.empty():
                    early["held"] = True  # 딥다이브가 다른 일 중이면 예전 방식(최종 글 뒤)으로
                    return
                if any(similar_start(c, sk) for sk in sent_count) or (cur_req and _norm(c)[:30] in _norm(cur_req)):
                    early["held"] = True  # 이미 보낸 지시와 같은 마디는 먼저 실행하지 않음 → 보통 길에서 '두 번까지'·끝내기 규칙 적용
                    return                # (사무 2: 같은 'say 제목' 이 먼저 실행 길로 40번 나가 단계 한도까지 감)
                early["started"] = True
                s.dir_streaming = True
                s.queue.put_nowait(("dir" + uuid.uuid4().hex[:6], None,
                                    c + SUP_TYPING))
                total_sent[_norm(c)[:40]] = total_sent.get(_norm(c)[:40], 0) + 1
                sent_count[_norm(c)[:40]] = sent_count.get(_norm(c)[:40], 0) + 1  # 먼저 실행한 마디도 '보낸 지시'로 셈
                log(f"  감독 마디 먼저 실행: {c!r}")
            else:
                s.live_notes.append(CONT + c)
                log(f"  감독 마디 이어 붙임: {c!r}")
            early["sent"].append(c)

    try:
        while time.time() - t0 < DIRECTOR_SECONDS and steps < DIRECTOR_STEPS:
            f = s.newest()
            if s.history and s.history[-1] is not hist_seen:  # 새로 끝난 일 → 기록 한 번 갱신 (글자 비교로는 마디 먼저 실행한 지시가
                hist_seen = h = s.history[-1]                 # 한 번도 안 맞아, 감독이 끝난 일을 모르고 다시 시킴: 사무 11)
                req = cur_req if (cur_req and str(h.get("rid", "")).startswith("dir")) else h["req"]
                last_done = f"{req.replace(SUP_TYPING, '')} -> {'; '.join(x[:600 if x.startswith(('say', 'note')) else 160] for x in h['steps'][-30:]) or 'nothing'}"
                if rep_n >= 2:
                    last_done += REPEAT_NOTE.format(n=rep_n)
            typed = [a["line"][5:].strip().strip('"') for a in s.act_log[goal_acts:] if a["line"].startswith("type ")]
            typed_txt = ("\nTEXT TYPED SO FAR in this goal (in order): " + mask_text(goal, " | ".join(x[:80] for x in typed[-15:]))) if typed else ""
            user_said = ""
            if s.dnotes:
                user_said = "\nThe user said meanwhile (follow it): " + " / ".join(s.dnotes)
                s.dnotes.clear()
            doing = (f"딥다이브 is NOW doing: {s.current.get('req')}\nsteps so far: " + "; ".join(s.current.get("steps", [])[-12:])) \
                if s.busy and s.current else "딥다이브 is idle."
            content: list = []
            if s.last_see:  # 딥다이브가 see 로 연 그림(도면)을 감독도 매번 봄 (전엔 딥다이브 쪽에서 비워져 감독이 못 봐 see 를 20분 되풀이)
                content += [{"type": "text", "text": "Image file 딥다이브 looked at (the drawing):"},
                            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + s.last_see}}]
            if f:
                content += [{"type": "text", "text": "Current screen:"},
                            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + small_jpeg(f.jpeg_b64, 1280)}}]
            content += auto_skills(goal)
            if s.dir_facts:
                content.append({"type": "text", "text": "COMPUTED WITH PYTHON ALREADY (use these exact values, never ask to compute again"
                                " unless a line says FAIL; the computing step is done with this as its evidence):\n" + s.dir_facts})
            content.append({"type": "text", "text": f"GOAL: {goal}\nYOUR PLAN SO FAR:\n{plan or '(none yet: make one)'}\n"
                                                    f"LAST FINISHED INSTRUCTION:\n{last_done}{typed_txt}\n{doing}"
                                                    f"{chr(10) + 'Already prepared to run next: ' + pending if pending else ''}{user_said}\nReply with the JSON."})
            td = time.time()
            early.update(sent=[], held=False, started=False)
            j = await _director_call(s, content, stream_typing,
                                     think=(not plan) or blocked >= 2 or any(x["status"] == "checking" for x in s.dsteps))
            if early["started"]:  # 마디별로 이미 실행 중: 남은 마디만 메모로 붙이고, 이 지시는 보낸 것으로 침
                fin = str((j or {}).get("next") or "").strip()
                rest = dir_clauses(fin)[len(early["sent"]):]
                for c in rest:
                    s.live_notes.append(CONT + c)
                s.dir_streaming = False
                if fin:
                    cur_req = fin
                    rep_n = 0 if GOON_RE.search(fin) else total_sent.get(_norm(early["sent"][0])[:40], 0)
                    sent_count[_norm(fin)[:40]] = sent_count.get(_norm(fin)[:40], 0) + 1
                    steps += 1
                    await s.send(t="director", state="sent", text=fin)
                log(f"  감독 지시 마디 실행: 먼저 {len(early['sent'])}마디, 나머지 {len(rest)}마디")
                if j:
                    sn: list = []
                    s.dsteps = merge_steps(s.dsteps, j.get("steps"), sn)
                    plan = (render_steps(s.dsteps) if s.dsteps else str(j.get("plan") or plan)) + ("\nFacts: " + str(j.get("facts"))[:1500] if j.get("facts") else "")
                    last_done += "".join("\n" + x for x in sn)
                    await s.send(t="director", state="plan", steps=s.dsteps)
                await asyncio.sleep(0.3)
                t_end = time.time() + DIRECTOR_TICK
                while time.time() < t_end and (s.busy or not s.queue.empty()):
                    await asyncio.sleep(0.2)
                continue
            if not j:
                await asyncio.sleep(1)
                continue
            sn = []
            s.dsteps = merge_steps(s.dsteps, j.get("steps"), sn)
            plan = (render_steps(s.dsteps) if s.dsteps else str(j.get("plan") or plan))[:3000] \
                + ("\nFacts: " + str(j.get("facts"))[:1500] if j.get("facts") else "")
            last_done = (last_done + "".join("\n" + x for x in sn))[-1500:]
            if s.dsteps:
                await s.send(t="director", state="plan", steps=s.dsteps)
                try:  # 학습 라벨: 감독 판단마다 단계표·지시·끼어들기 기록
                    TRACE_DIR.mkdir(parents=True, exist_ok=True)
                    with (TRACE_DIR / f"director_{time.strftime('%Y%m%d')}.jsonl").open("a", encoding="utf-8") as fh:
                        fh.write(mask_text(goal, json.dumps({"t": round(time.time(), 3), "goal": goal, "steps": s.dsteps, "next": j.get("next"),
                                             "when": j.get("when"), "status": j.get("status"), "rejected": sn,
                                             "optimistic": sum(1 for x in s.dsteps if x["status"] == "checking")}, ensure_ascii=False)) + "\n")
                except Exception:  # noqa: BLE001
                    pass
            nxt, when, status = str(j.get("next") or "").strip(), str(j.get("when") or "after"), str(j.get("status") or "working")
            nxt = nxt.replace(SUP_TYPING.strip(), "").strip()
            if " -> " in nxt and cur_req and _norm(nxt.split(" -> ")[0])[:40] == _norm(cur_req.replace(SUP_TYPING, ""))[:40]:
                nxt = ""  # '방금 끝난 일' 기록을 지시로 되뱉음 (사무 11)
                if not s.busy:
                    last_done += SAME_AGAIN if SAME_AGAIN not in last_done else ""
                    blocked += 1  # 두 번이면 다음 판단은 생각을 켬 (사무 12: 빈 지시 22번 헛돎)
            say = str(j.get("say") or "").strip()
            log(f"  감독 ({time.time() - td:.1f}s) [{status}/{when}] → {nxt!r}")
            await s.send(t="director", state=status, plan=plan, next=nxt, when=when, say=say)
            if say:
                await s.send(t="act", id="director", line=f'say "{mask_secrets(s, say)[:150]}"', target="director")
            if status == "done" and (("[ ]" in plan) or any(x["status"] != "done" for x in s.dsteps)):  # 안 끝난 단계가 남음 → 계속
                last_done += "\n(You said done, but your plan still has unchecked [ ] items. Continue with them.)"
                status = "working"
            if status == "done" and not s.busy:
                break
            if nxt and s.dsteps and finishes(nxt) and unfinished_before_save(s.dsteps):
                last_done += "\n(Hold the save/export step: earlier steps are not all done with evidence yet. Verify them first.)"
                when = "wait"  # 되돌릴 수 없는 단계는 앞 단계가 모두 증거로 끝난 뒤에만
            if nxt and sum(1 for x in s.dsteps if x["status"] == "checking") > 1:
                last_done += "\n(Two steps are unverified; check the older one before going further.)"
                when = "wait"
            if nxt and (_norm(nxt) == _norm(s.current.get("req", "")) or (cur_req and _norm(nxt) == _norm(cur_req))):
                if not s.busy and s.queue.empty():
                    last_done += SAME_AGAIN if SAME_AGAIN not in last_done else ""
                    blocked += 1
                when = "wait"  # 지금 하는/방금 한 지시와 같음 → 끼어들거나 다시 보내지 않음 (실사용: see 를 4번 끼어들기)
            if nxt.lower().startswith("see ") and _norm(nxt) in seen_args:  # 같은 그림·같은 부분을 또
                last_done += "\n(The drawing is shown to you above. Read its numbers into your plan and give the next real step.)"
                when = "wait"
                blocked += 1
            elif nxt and when != "wait":
                pass  # blocked 는 지시를 실제로 보냈을 때만 0 으로 (여기서 지우면 '두 번까지' 막힘이 영원히 돌아감: 사무 과제 15분 맴돎)
            if (blocked >= 6 and len(s.act_log) - act_at_block < 8) or blocked >= 10:  # 막힌 답 되풀이(진전 없음 6번, 무조건 10번) → 멈춤
                await s.send(t="act", id="director", line='say "감독이 같은 지시를 되풀이해서 멈췄어요"', target="director")
                break
            if nxt and when == "now" and s.busy and (s.live_notes or time.time() - last_interject < DIRECTOR_COOLDOWN):
                when = "after"  # 끼어든 말을 아직 반영 중이거나 방금 끼어듦 → 잇달아 끼어들지 않음 (위키 과제: 7초마다 끼어들어 헛돎)
            if nxt and when == "now" and s.busy:  # 작동 중 끼어들기: 끊지 않고 딥다이브의 다음 줄부터 반영
                last_interject = time.time()
                if not s.live_notes or _norm(s.live_notes[-1]) != _norm(nxt):
                    s.live_notes.append(nxt)
                    log(f"  감독 끼어들기(실시간): '{s.current.get('req', '')[:40]}' 중 → {nxt!r}")
                    await s.send(t="director", state="interject", text=nxt)
            elif nxt and when != "wait":
                if nxt == cur_req and not s.busy:  # 방금 끝난 지시를 또 냄(see 7번) → 다시 판단시키기
                    last_done += f"\n(You just gave '{nxt}' and it was carried out. Give the NEXT step, not the same one.)"
                    blocked += 1
                    continue
                pending = nxt
                pending_busy, pending_acts = s.busy, len(s.act_log)  # 일하는 중에 준비한 지시는 끝난 뒤 낡았을 수 있음
            if pending and pending_busy and not s.busy and s.queue.empty() and len(s.act_log) - pending_acts >= 8:
                log(f"  감독: 일하는 중에 준비한 지시는 낡아 버림 → 새 화면으로 다시 판단: {pending[:50]!r}")
                pending, pending_busy = None, False  # r16: 루프가 끝난 뒤 '2번째 조각 확인' 낡은 지시가 들어감
                continue
            if pending:
                k = _norm(pending)[:40]
                import difflib
                for sk in list(sent_count):  # 글자만 조금 다른 같은 지시도 같은 것으로 셈 (한글: '창 제목 확인' 25번)
                    if sk != k and difflib.SequenceMatcher(None, sk, k).ratio() >= 0.75:
                        k = sk
                        break
                if sent_count.get(k, 0) >= 2 and len(s.act_log) - sent_acts.get(k, 0) >= 8 and (
                        total_sent.get(k, 0) < 6 or GOON_RE.search(pending)):
                    sent_count[k] = 1  # 같은 '이어서 계속' 지시라도 그 사이 플레이어가 실제로 일을 했으면 다시 허용 (r14: 조각 8에서 감독이 스스로 멈춤)
                rt = retyped(pending, s.act_log[goal_acts:]) if k not in retype_told else []
                if rt:  # 이미 친 글을 또 치라는 지시는 한 번 되묻기 (사무 11: 제목이 두 번 들어감)
                    retype_told.add(k)
                    last_done += (f"\n(Already typed earlier in this goal: {'; '.join(rt)[:200]}. Typing it again may duplicate it, and your instruction was prepared before 딥다이브 finished. "
                                  "Give the next step; repeat it only if the screen shows that text is missing.)")
                    log(f"  감독: 이미 친 글이라 되물음: {pending[:60]!r}")
                    pending = None
                    blocked += 1
                    continue
                if sent_count.get(k, 0) >= 2:  # 같은 지시는 두 번까지 (house.stl 확인 20번 되풀이)
                    last_done += (f"\n(You already gave '{pending[:60]}' twice and it was done. If the goal is met, reply status done; "
                                  "otherwise give a different next step.)")
                    pending = None
                    blocked += 1
            # 딥다이브가 쉬면 준비해 둔 지시를 바로 넘김 (미리 생각이 이미 돌았으면 0초에 시작)
            if pending and not s.busy and s.queue.empty():
                blocked = 0
                act_at_block = len(s.act_log)
                sent_count[k] = sent_count.get(k, 0) + 1
                sent_acts[k] = len(s.act_log)
                total_sent[k] = total_sent.get(k, 0) + 1
                rep_n = 0 if GOON_RE.search(pending) else total_sent[k]
                rid = "dir" + uuid.uuid4().hex[:6]
                s.typing = ""
                await s.queue.put((rid, None, pending))
                await s.send(t="director", state="sent", text=pending)
                if pending.lower().startswith("see "):
                    seen_args.add(_norm(pending))
                prev_label = "redo" if (cur_req and _norm(pending)[:40] == _norm(cur_req)[:40]) else "ok"
                await s.send(t="director", state="label", prev=prev_label, prev_text=cur_req or "")
                cur_req, pending = pending, None
                steps += 1
                await asyncio.sleep(0.5)
            # 다음 판단: 일하는 중이면 DIRECTOR_TICK 뒤, 쉬면 바로
            t_end = time.time() + (DIRECTOR_TICK_BUSY if s.busy else DIRECTOR_TICK)  # 루프 실행 중엔 덜 자주 봄(GPU를 플레이어에게)
            while time.time() < t_end and (s.busy or not s.queue.empty()):
                await asyncio.sleep(0.2)
    except asyncio.CancelledError:
        log("감독 멈춤")
        raise
    finally:
        log(f"감독 끝 ({steps}지시, {time.time() - t0:.0f}s)")
        if REFLECT and steps:
            done_all = bool(s.dsteps) and all(x["status"] == "done" for x in s.dsteps)
            secs = secrets_in(goal)
            g2, p2, l2 = goal, plan, last_done
            for sec in secs:
                g2, p2, l2 = g2.replace(sec, "****"), p2.replace(sec, "****"), l2.replace(sec, "****")
            asyncio.create_task(reflect_goal(g2, p2, l2, "success" if done_all else "unfinished"))
        me = asyncio.current_task()
        if s.director is me or s.director is None:
            # 이 감독이 지금 감독일 때만 공용 상태를 정리 (예전 감독의 finally 가 새 목표의 goal·director 를 지우던 버그:
            # 새 목표가 0초에 '목표 끝', 끝난 감독의 지시가 다음 과제에 끼어듦)
            s.goal = ""
            s.dir_facts = ""
            s.dsteps = []
            s.live_notes.clear()
            s.dir_streaming = False
            kept = []
            while not s.queue.empty():
                item = s.queue.get_nowait()
                if not str(item[0]).startswith("dir"):
                    kept.append(item)  # 사용자가 넣은 지시는 남김
            for item in kept:
                s.queue.put_nowait(item)
            if s.busy and str(s.current.get("rid", "")).startswith("dir"):
                restart_worker(s)  # 이 감독이 시킨 플레이어 일은 목표와 함께 끝냄
            s.director = None
            await s.send(t="director", state="end", steps=steps, gid=gid)
        else:
            await s.send(t="director", state="end", steps=steps, gid=gid, superseded=True)


REFLECT = os.environ.get("REFLECT", "1") == "1"
REFLECT_SYS = ("You review a finished computer task by an agent and write what to remember for NEXT TIME, for this kind of work. "
               "Only general lessons (how this app or kind of task works, what failed and the fix, a recipe that worked). "
               "No numbers, names, ids or passwords that belong only to this one task. At most 3 short rules, English or Korean. "
               "Write what to DO differently (the control, key or order that works), not reminders to verify, confirm or check. "
               "EXISTING SKILLS are listed: do not repeat what they say, and reuse an existing auto_ skill's name (without auto_) for the same kind of work. "
               "Reply JSON only: {\"skill\": \"snake_case name of the app or task kind\", \"when\": \"regex words that would appear in such "
               "requests, separated by |\", \"rules\": [\"...\"]}. If there is nothing new worth keeping, reply {\"rules\": []}.")


async def reflect_goal(goal: str, plan: str, last_done: str, outcome: str) -> None:
    """목표가 끝나면 감독이 다음을 위한 규칙 1~3줄을 skills/auto_<이름>.md 에 남긴다(기계가 쓴 것, 사람이 검토)."""
    try:
        names = ", ".join(sorted(x.stem for x in SKILLS.glob("*.md")))
        known = "\n".join(x.get("text", "") for x in auto_skills(goal))
        r = await http.post(DIRECTOR_URL, json={"model": DIRECTOR_MODEL, "temperature": 0.2, "max_tokens": 2000,
                                                "reasoning_effort": "low", "id_slot": DIRECTOR_SLOT, "messages": [
            {"role": "system", "content": REFLECT_SYS},
            {"role": "user", "content": f"EXISTING SKILLS: {names}\n{known[:6000]}\n\nGOAL: {goal}\nOUTCOME: {outcome}\nFINAL PLAN:\n{plan[:2500]}\nLAST STEPS:\n{last_done[-1500:]}"}]})
        txt = r.json()["choices"][0]["message"].get("content") or ""
        m = re.search(r"\{.*\}", txt, re.S)
        j = json.loads(m.group(0)) if m else {}
        rules = [str(x).strip() for x in (j.get("rules") or []) if str(x).strip()][:3]
        name = re.sub(r"[^a-z0-9_]", "", str(j.get("skill") or "").lower())[:30]
        if not rules or not name:
            return
        # 손으로 정리한 스킬이 이미 있는 일이면 바로 쓰지 않고 pending/ 에 두고 검토를 기다림 (성공 여부는 딥다이브 스스로의 판단이라,
        # 채점에서 떨어진 3D 판이 '층마다 같은 목록을 써라' 를 성공 요령으로 남겼음, 2026-12-22)
        hand = any(not x["text"].startswith("Skill auto_") for x in auto_skills(goal))
        d = SKILLS / "pending" if hand else SKILLS
        d.mkdir(exist_ok=True)
        f = d / f"auto_{name}.md"
        if f.exists():
            lines = f.read_text(encoding="utf-8").splitlines()
        else:
            when = str(j.get("when") or name).strip()[:200]
            lines = [f"# machine-written lessons for {name} (from finished goals; review before trusting)", f"when: {when}"]
        day = time.strftime("%m-%d")
        lines += [f"- [{day}, {outcome}] {x}" for x in rules]
        head, body = lines[:2], lines[2:]
        f.write_text("\n".join(head + body[-40:]) + "\n", encoding="utf-8")
        log(f"  배움 기록: {f.name} +{len(rules)}줄")
    except Exception as e:  # noqa: BLE001
        log("  배움 기록 오류:", repr(e)[:120])


SESSIONS: list = []


def start_director(s: Session, goal: str) -> None:
    for o in list(SESSIONS):  # 같은 PC 를 몰므로 다른 연결의 감독도 멈춤 (연결 두 개면 감독 둘이 다툼)
        if o is not s:
            stop_director(o)
    stop_director(s)
    s.dnotes.clear()
    LOG_SECRETS[:] = secrets_in(goal)
    s.big_plans, s.overlays, s.overlay_told = set(), set(), 0
    s.director = asyncio.create_task(run_director(s, goal))


def stop_director(s: Session) -> None:
    if s.director is not None and not s.director.done():
        s.director.cancel()
    s.director = None


async def worker(s: Session) -> None:
    while True:
        rid, wav_b64, typed = await s.queue.get()
        try:
            await run_request(s, rid, wav_b64, typed)
        except asyncio.CancelledError:
            await s.send(t="end", id=rid, cancelled=True)
            raise
        except Exception as e:  # noqa: BLE001
            import traceback
            log("요청 오류:", repr(e), traceback.format_exc()[-600:].replace("\n", " | "))
            await s.send(t="error", id=rid, message=str(e)[:300])
            await s.send(t="end", id=rid, took=0)


# 화면 감시·알아채기는 작은 모델로: 두뇌(Muse turbo)는 자리가 하나라 감시가 쓰면 지시가 줄 서고 미리 읽은 캐시도 밀려난다
HELPER_URL = os.environ.get("HELPER_URL", "http://127.0.0.1:8450/v1/chat/completions")
HELPER_MODEL = os.environ.get("HELPER_MODEL", "hand-base")


async def ask_text(system: str, content: list, max_tokens: int = 60) -> str:
    r = await http.post(HELPER_URL, json={
        "model": HELPER_MODEL, "temperature": 0, "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]})
    r.raise_for_status()
    return (r.json()["choices"][0]["message"]["content"] or "").strip()


def frame_parts(clip: list[Frame]) -> list:
    out = []
    for i, f in enumerate(clip):
        out.append({"type": "text", "text": "NOW:" if i == len(clip) - 1 else f"{clip[-1].ts - f.ts:.1f}s before:"})
        out.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + f.jpeg_b64}})
    return out


WATCH_SYS = ("You watch a Windows screen for the user. For each numbered condition, decide if it is true on the NOW screen. "
             "Reply with only the numbers that are true, separated by spaces, or the word none.")
NOTICE_SYS = ("You are a live assistant watching the user's screen while they are silent. The screen just changed. "
              "If something appeared that the user would clearly want to hear about right now (an error or warning dialog, "
              "a finished download or install, a new message or call, a page they were waiting for finished loading), reply with "
              "one line: say \"<one short Korean sentence about it>\". Otherwise reply exactly: none. Do not describe ordinary screens.")


async def watcher(s: Session) -> None:
    """말이 없어도 화면을 계속 본다: 걸어 둔 조건 확인 + 큰 변화 알아채기. 요청을 처리하는 중에는 쉰다."""
    last_check = 0.0
    last_seq = 0
    while True:
        await s.new_frame.wait()
        await asyncio.sleep(0.05)
        f = s.newest()
        if not f or f.seq == last_seq or s.busy or not s.queue.empty():
            if f:
                await asyncio.sleep(0.2)
            continue
        if time.time() - last_check < WATCH_EVERY_S:
            await asyncio.sleep(WATCH_EVERY_S - (time.time() - last_check))
            continue
        last_seq, last_check = f.seq, time.time()
        try:
            if s.watches:
                conds = "\n".join(f"{i + 1}. {w['cond']}" for i, w in enumerate(s.watches))
                out = await ask_text(WATCH_SYS, frame_parts(s.clip()[-2:]) + [{"type": "text", "text": conds}], 20)
                hits = sorted({int(n) - 1 for n in re.findall(r"\d+", out) if 0 < int(n) <= len(s.watches)})
                if hits and not s.busy:
                    fired = [s.watches[i] for i in hits]
                    s.watches = [w for i, w in enumerate(s.watches) if i not in hits]
                    for w in fired:
                        log(f"  감시 조건 맞음: {w['cond']} -> {w['then']}")
                        await s.send(t="watch", watches=[x["cond"] for x in s.watches], fired=w["cond"])
                        await s.queue.put((uuid.uuid4().hex[:8], None,
                                           f"[화면을 보다가 스스로 반응: '{w['cond']}' 이(가) 보임] {w['then']}"
                                           + (" (이 게임을 계속 해)" if w.get("long") else "")))
                    continue
            if PROACTIVE and s.change >= NOTICE_CHANGE and time.time() - s.last_notice[0] > NOTICE_COOLDOWN_S:
                s.change = 0.0
                out = await ask_text(NOTICE_SYS, frame_parts(s.clip()), 60)
                log(f"  화면 변화 살펴봄 ({s.clip()[-1].seq}): {out[:80]!r}")
                first = (out.splitlines() or [""])[0].strip()
                msg_ = re.sub(r'^\s*say\s*', "", first).strip().strip('"').strip()
                if msg_ and not re.match(r"^(none|없음)\b", msg_, re.I) and msg_ != s.last_notice[1] and not s.busy:
                    s.last_notice = (time.time(), msg_)
                    log(f"  스스로 알림: {msg_}")
                    await s.send(t="act", id="notice", line=f'say "{msg_}"', target="notice")
        except Exception as e:  # noqa: BLE001
            log("  감시 오류:", repr(e)[:200])


# 밖(테일스케일 없는 PC)에서 들어올 때 쓰는 열쇠. 비어 있으면 검사 안 함(테일넷 안 전용일 때).
QDIVE_KEY = os.environ.get("QDIVE_KEY", "")


def key_ok(headers, params) -> bool:
    if not QDIVE_KEY:
        return True
    if headers.get("tailscale-user-login"):
        return True  # 테일넷 안(tailscale serve 가 붙여 줌, Funnel 로 온 요청에는 없음)
    got = headers.get("x-qdive-key") or params.get("key") or ""
    return len(got) == len(QDIVE_KEY) and all(a == b for a, b in zip(got, QDIVE_KEY))


@app.post("/ground/v1/chat/completions")
async def ground_proxy(req: Request):
    """PC 의 ground.py 가 위치 모델을 이 중계기로 부른다(위치 모델 주소를 따로 열지 않으려고)."""
    if not key_ok(req.headers, req.query_params):
        return Response(status_code=401)
    r = await http.post(GROUND_URL, content=await req.body(), headers={"content-type": "application/json"})
    return Response(content=r.content, status_code=r.status_code, media_type="application/json")


@app.get("/health")
async def health():
    return {"ok": True, "planner": PLANNER_MODEL, "hear": HEAR, "skills": skill_index()}


async def drop_waiting(s: Session) -> None:
    """줄 서 있던(아직 시작 안 한) 지시를 버린다. 새 지시가 오면 예전 지시는 하지 않음 (사용자 요구, 2026-12-18)."""
    while not s.queue.empty():
        old_rid = s.queue.get_nowait()[0]
        log(f"  (새 지시가 와서 기다리던 지시 {old_rid} 버림)")
        await s.send(t="end", id=old_rid, took=0, cancelled=True)


def restart_worker(s: Session) -> None:
    """하던 일을 끊고 일꾼을 새로 띄움."""
    if s.wk:
        s.wk.cancel()
    s.busy = False
    s.wk = asyncio.create_task(worker(s))


async def take_text(s: Session, rid: str, typed: str) -> None:
    """늘 듣는 모델이 잡은 지시(글자). 일하는 중이면 끼어들고, 새 지시만 남긴다."""
    if not (looks_like_request(typed) or STOP_RE.match(typed)):
        log(f"  (늘 듣기: 지시 아님으로 무시: {typed!r})")
        return
    await s.send(t="heard", id=rid, text=typed)
    if s.busy:
        s.interrupted = dict(s.current)
        restart_worker(s)
        log(f"  끼어들기: '{s.interrupted.get('req')}' 멈춤 → {typed!r}")
    await drop_waiting(s)
    if STOP_RE.match(typed):
        s.interrupted = {}
        await s.send(t="end", id=rid, took=0, cancelled=True)
        return
    await s.queue.put((rid, None, typed))


EARS_PROMPT = ("당신은 사용자의 윈도우 화면을 실시간으로 보고 듣는 비서의 귀다. 사용자가 컴퓨터에게 무언가를 시키거나 물으면 "
               "한국어 한 줄로만 답한다: '요청: <사용자가 한 말 그대로>'. 앱·게임·탭 이름은 화면에 보이는 표기로 쓴다. "
               "컴퓨터에게 한 말이 아니면(혼잣말, 다른 사람과의 대화, 텔레비전, 잡음) 아무 말도 하지 않는다. "
               "자주 나오는 이름: {vocab}")


async def ears(s: Session) -> None:
    """MiniCPM-o 전이중 세션: PC 소리 1초 + 최신 화면 1장을 1초마다 넣고, '요청:' 줄이 나오면 지시로 넘긴다."""
    import numpy as np
    import websockets

    while True:
        try:
            async with websockets.connect(MINICPM_URL, max_size=None, open_timeout=10) as mw:
                await mw.send(json.dumps({"type": "session.init", "payload": {
                    "mode": "full_duplex", "use_tts": False, "system_prompt": EARS_PROMPT.format(vocab=vocab())}},
                    ensure_ascii=False))
                created = json.loads(await asyncio.wait_for(mw.recv(), 30))
                if created.get("type") != "session.created":
                    raise RuntimeError(f"session.init: {str(created)[:200]}")
                log("  귀(MiniCPM-o) 세션 열림", created.get("session_id"))
                await s.send(t="hello", stream_audio=True, ears="MiniCPM-o")
                started = time.time()
                st = {"voice": 0.0, "speaking": False, "said": 0.0}

                async def pump():
                    nxt = time.time()
                    while True:
                        nxt += 1.0
                        await asyncio.sleep(max(0.0, nxt - time.time()))
                        if len(s.abuf) > 96000:  # 3초 넘게 밀리면 오래된 소리는 버림
                            del s.abuf[:-32000]
                        pcm = bytes(s.abuf[:32000])
                        del s.abuf[:32000]
                        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                        if len(a) < 16000:
                            a = np.pad(a, (0, 16000 - len(a)))
                        if len(a) and float(np.sqrt(np.mean(a ** 2))) > 0.015:
                            st["voice"] = time.time()
                        inp: dict = {"audio": base64.b64encode(a.astype("<f4").tobytes()).decode(), "max_slice_nums": 1}
                        f = s.newest()
                        if f:
                            inp["video_frames"] = [f.jpeg_b64]
                        await mw.send(json.dumps({"type": "input.append", "input": inp}))
                        now = time.time()
                        if (now - started > EARS_RESET_S and not st["speaking"]
                                and now - st["voice"] > 3 and now - st["said"] > 3):
                            log("  귀 세션 새로 엶 (문맥 비우기)")
                            await mw.close()
                            return

                pt = asyncio.create_task(pump())
                texts: dict[str, str] = {}
                try:
                    async for raw in mw:
                        m = json.loads(raw)
                        typ = m.get("type")
                        if typ == "response.output.delta":
                            if m.get("kind") == "text":
                                st["speaking"] = True
                                rk = str(m.get("response_id", ""))
                                texts[rk] = texts.get(rk, "") + (m.get("text") or "")
                            elif m.get("kind") == "listen":
                                st["speaking"] = False
                        elif typ == "response.done":
                            rk = str(m.get("response_id", ""))
                            out = (m.get("text") or texts.pop(rk, "")).strip()
                            texts.pop(rk, None)
                            st["speaking"], st["said"] = False, time.time()
                            hit = re.search(r"요청\s*[:：]\s*(.+)", out)
                            req = (hit.group(1) if hit else "").strip().strip("\"'“”‘’ ")
                            log(f"  귀: {out!r} (response {rk}, 최근 소리 {time.time() - st['voice']:.1f}초 전)")
                            if EARS_ACT and req and not re.match(r"^(없음|none|-)", req, re.I):
                                await take_text(s, uuid.uuid4().hex[:8], req)
                        elif typ in ("session.closed", "error"):
                            log("  귀 세션 끝:", str(m)[:200])
                            break
                finally:
                    pt.cancel()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log("  귀(MiniCPM-o) 연결 오류:", repr(e)[:200])
            await s.send(t="hello", stream_audio=False)  # 그동안 PC 는 말 조각을 보냄 (Whisper 길)
        await asyncio.sleep(2)


@app.websocket("/live")
async def live(ws: WebSocket):
    if not key_ok(ws.headers, ws.query_params):
        await ws.close(code=4401)
        log("열쇠 없는 연결 거절")
        return
    await ws.accept()
    s = Session(ws=ws)
    SESSIONS.append(s)
    log("PC 연결")
    restart_worker(s)
    wt = asyncio.create_task(watcher(s))
    we = asyncio.create_task(ears(s)) if HEAR == "minicpm" else None
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            t = msg.get("t")
            if t == "frame":
                s.seq += 1
                s.frames.append(Frame(s.seq, time.time(), msg["jpeg"], int(msg.get("w", 0)), int(msg.get("h", 0))))
                s.frames = s.frames[-12:]
                s.app = msg.get("app", s.app)
                s.change = max(s.change, float(msg.get("change", 0.0)))
                s.new_frame.set()
                if not s.busy and not s.typing and s.pin is None and not s.chat and float(msg.get("change", 0.0)) > 0:
                    schedule_warm(s, s.typing or None)  # (채팅을 안 쓰는 PC 만) 쉬는 동안 새 화면을 미리 읽어 둠
            elif t == "compose":  # 채팅 입력칸에 포커스: 지금 화면을 고정하고 미리 읽어 둠 (첫 글자 전에 화면 값 1.9초를 먼저 냄)
                s.app = msg.get("app", s.app)
                s.chat = True
                s.pin = s.newest()
                if s.busy:
                    s.warm_after = True  # 일하는 중이면 끝나자마자 읽음
                else:
                    schedule_warm(s, None, delay=0.0)
            elif t == "typing":  # 채팅창에 입력 중(0.3초 멈춤마다): 화면 + 입력 중 글을 미리 읽혀 둠
                was = s.typing
                s.typing = str(msg.get("text") or "")
                s.app = msg.get("app", s.app)
                if s.typing and s.pin is None:
                    s.pin = s.newest()  # 입력하는 동안은 이 화면으로 고정 (compose 때 이미 고정했으면 그 화면 = 미리 읽은 화면 유지)
                elif not s.typing and msg.get("blur"):
                    s.pin = None  # 입력칸을 떠날 때만 고정 해제
                if s.typing:
                    # 진행 중인 화면 미리 읽기는 끊지 않는다(끊으면 다 읽은 화면 값이 날아감). 미리 생각은 그 뒤에 줄 서서 캐시를 이어 씀
                    schedule_spec(s, s.typing)  # 미리 생각이 곧 미리 읽기(같은 앞부분)도 겸함
                else:
                    cancel_spec(s)  # 멈추면 문장 끝을 추측하고 첫 명령까지 미리 만들어 둠 (실행은 Enter 뒤)
            elif t == "utter":
                s.typing = ""
                rid = msg.get("id") or uuid.uuid4().hex[:8]
                s.app = msg.get("app", s.app)
                if s.handoff_ev is not None and re.match(r"^\s*(계속|다\s*했|했어|완료|됐어|continue|ok)\b", msg.get("text") or "", re.I):
                    s.handoff_ev.set()
                    await s.send(t="end", id=rid, took=0)
                    continue
                if s.busy and msg.get("barge", True):
                    # 일하는 중에 말함: 먼저 받아써서 진짜 지시일 때만 끼어든다 (식구 목소리·잡음은 무시)
                    typed = msg.get("text")
                    # HEAR=omni 여도 받아씀: 안 그러면 빈 글자 → '지시 아님'으로 새 지시가 무시됨 (실사용: 예전 지시만 계속 함)
                    if not typed and msg.get("wav"):  # text 가 "" 로 와도 받아씀 (실사용: 빈 글자로 새 지시가 버려짐)
                        try:
                            typed = await transcribe(msg["wav"])
                        except Exception as e:  # noqa: BLE001
                            log("  끼어들기 받아쓰기 오류:", repr(e)[:120])
                            typed = ""
                    if not (looks_like_request(typed or "") or STOP_RE.match(typed or "")):
                        log(f"  (일하는 중 들린 말, 지시 아님으로 무시: {typed!r})")
                        await s.send(t="end", id=rid, took=0, ignored=True)
                        continue
                    await s.send(t="heard", id=rid, text=typed)
                    if s.director is not None:
                        if STOP_RE.match(typed or ""):
                            stop_director(s)
                        else:
                            s.dnotes.append(typed)
                    s.interrupted = dict(s.current)
                    restart_worker(s)
                    log(f"  끼어들기: '{s.interrupted.get('req')}' 멈춤 → {typed!r}")
                    await drop_waiting(s)
                    if STOP_RE.match(typed or ""):
                        s.interrupted = {}
                        continue  # "그만"이면 멈추기만
                    await s.queue.put((rid, None, typed))
                    continue
                if s.handoff_ev is not None and re.match(r"^\s*(계속|다\s*했|했어|완료|됐어|continue|ok)\b", msg.get("text") or "", re.I):
                    s.handoff_ev.set()  # 사람 차례 끝 → 하던 일 이어서
                    await s.send(t="end", id=rid, took=0)
                    continue
                gm = GOAL_RE.match(msg.get("text") or "")
                if gm:  # 긴 일: 감독 모드
                    await s.send(t="end", id=rid, took=0, director=True)
                    start_director(s, gm.group(2).strip())
                    continue
                if s.director is not None and msg.get("text"):
                    if STOP_RE.match(msg["text"]):
                        stop_director(s)
                        await s.send(t="end", id=rid, took=0)
                        continue
                    s.dnotes.append(msg["text"])  # 감독 중 사용자의 말: 이번 지시로도 하고, 감독도 알게
                # 가장 최근 지시만: 아직 시작 못 하고 기다리던 예전 지시는 버린다
                await drop_waiting(s)
                await s.queue.put((rid, msg.get("wav"), msg.get("text")))
            elif t == "audio":  # 늘 듣기: 16kHz int16 소리 조각 (0.5초씩)
                s.abuf.extend(base64.b64decode(msg.get("pcm", "")))
            elif t == "did":
                fut = s.did.get(msg.get("act", ""))
                if msg.get("image"):  # see <path>: 그림 파일을 다음 차례에 두뇌에게 보여 줌
                    s.see_images.append(msg["image"])
                    if not str(msg.get("result", "")).startswith("close-up"):
                        s.last_see = msg["image"]  # 감독에게는 전체 그림만 계속 보임
                if fut and not fut.done():
                    fut.set_result(str(msg.get("result", "ok")))
            elif t == "resume":  # 채팅창의 '계속' 버튼(사람 차례 끝)
                if s.handoff_ev is not None:
                    s.handoff_ev.set()
            elif t == "stop":  # 지금 하던 일 멈추고 쌓인 지시도 버림 (감독도)
                stop_director(s)
                while not s.queue.empty():
                    s.queue.get_nowait()
                restart_worker(s)
                await s.send(t="stopped")
            elif t == "ping":
                await s.send(t="pong", ts=msg.get("ts"))
    except WebSocketDisconnect:
        log("PC 연결 끊김")
    finally:
        stop_director(s)
        if s in SESSIONS:
            SESSIONS.remove(s)
        if s.wk:
            s.wk.cancel()
        wt.cancel()
        if we:
            we.cancel()


if __name__ == "__main__":
    log(f"relay :{PORT} planner={PLANNER_MODEL} hear={HEAR} tools={TOOL_MODE} skills={skill_index()}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", ws_max_size=16 * 1024 * 1024)
