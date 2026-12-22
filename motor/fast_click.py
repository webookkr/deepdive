"""빠른 클릭 구조: Qwen4(눈+두뇌, 다음 한 걸음) → UI-Venus(정확한 위치) → 진짜 커서 클릭.
동반자 아이콘이 커서와 함께 날고, 말풍선에 '지금 무엇을 왜 하는지'를 띄운다.

  python fast_click.py --app "Vampire Crawlers" "출발 눌러서 어드벤처 시작하고 진행해"

멈춤: 마우스를 직접 움직이기, 동반자 알약의 멈춤, Ctrl+Shift+Q, --seconds 초과.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "D:/freefall/ptt")

import requests  # noqa: E402
from PIL import Image, ImageChops, ImageGrab  # noqa: E402

import drive  # noqa: E402  (진짜 커서: 곡선 이동·클릭·키·글자, 사람 손 감지)
from overlay import Overlay  # noqa: E402  (동반자 아이콘·말풍선, 화면 캡처에서 제외됨)
from run_motor import find_window, monitor_rect, planner_url, stop_keys_down  # noqa: E402

user32 = ctypes.windll.user32
GROUND_URL = os.environ.get("QDIVE_GROUND_URL", "")  # 비우면 planner 주소의 포트만 8446으로
SEE = (1280, 720)

SYSTEM = """You operate a Windows PC for the user by looking at screenshots, one step at a time.
Each turn you get the current screenshot of the monitor where the target app is, the user's goal, and your last steps.
Reply with ONE JSON object only:
{"say": "<1 short Korean sentence telling the user what you see and what you do now>",
 "action": "click" | "double_click" | "right_click" | "key" | "type" | "wait" | "open_url" | "open_app" | "done",
 "target": "<for clicks: short English description of the exact element, with its visible text and position, e.g. 'blue button labeled 출발 at bottom center'>",
 "key": "<for key: e.g. enter, esc, space, ctrl+a, w>",
 "text": "<for type; for open_url the full URL (e.g. https://www.google.com/search?q=...); for open_app the program name (e.g. notepad, chrome)>",
 "seconds": <for wait: 0.5-3>}
Rules: one action per turn. Prefer clicking visible buttons/cards. If the last click changed nothing, choose a different target or a key.
A red cross on the screenshot marks where your last click landed: if it is not on the element you meant, describe the target more exactly.
To search the web or open a site, prefer open_url with the full URL (it opens a browser tab directly) over clicking address bars.
In games, keep playing toward the goal; when an animation or enemy turn runs, use wait.
Do not loop: if the same 2-3 actions repeat without progress (e.g. esc -> enter -> esc), try something new
(walk forward onto an item to pick it up, turn, or a different key).
Use done only when the goal is fully reached. If the goal asks you to find out or tell something,
the "say" of your done reply MUST contain that answer itself (1-2 Korean sentences from what is on screen), not a promise to tell.
If you waited 3 times and the screen did not change, stop waiting and act (enter, space, a number key, or click)."""


def jpeg_b64(img: Image.Image, size=SEE, q=80) -> str:
    b = io.BytesIO()
    img.convert("RGB").resize(size, Image.BILINEAR).save(b, "JPEG", quality=q)
    return base64.b64encode(b.getvalue()).decode()


KEYS_ONLY = ("\nIMPORTANT: this app has locked the mouse cursor, so clicks are impossible. "
             "Use only key actions, and only the keys the app guide says work. "
             "If moving forward changed nothing, you are facing a wall: turn (q / e or left / right) and look again.")


def unstick() -> None:
    """한/영(VK_HANGUL)이 '눌린 채'로 끼는 일이 반복됨(원격 데스크톱 쪽으로 추정). 이 PC에선 오른쪽 Alt처럼 굴어
    W가 Alt+W(작업 전환)로 바뀐다. 매 걸음 전에 떼어 준다."""
    for vk in (0x15, 0x12, 0xA4, 0xA5):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), 2, 0)


def hide_stale_tips(pid: int) -> None:
    """대상 앱의 떠 있는 툴팁 창(카톡 KakaoTalkShadowWnd 등)이 목록 위에 남아 클릭을 가로채는 것을 숨긴다."""
    import ctypes.wintypes as wt
    found = []

    def cb(h, _):
        if user32.IsWindowVisible(h) and pid_of(h) == pid:
            c = ctypes.create_unicode_buffer(80)
            user32.GetClassNameW(h, c, 80)
            r = wt.RECT()
            user32.GetWindowRect(h, ctypes.byref(r))
            small_top = (user32.GetWindowLongW(h, -20) & 8) and (r.bottom - r.top) < 80  # 떠 있는 작은 툴팁
            if "shadow" in c.value.lower() or "tooltip" in c.value.lower() or small_top:
                found.append(h)
        return True
    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)(cb), 0)
    for h in found:
        user32.ShowWindow(h, 0)  # SW_HIDE


def pid_of(h: int) -> int:
    import ctypes.wintypes as wt
    p = wt.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(p))
    return p.value


def cursor_still(seconds: float = 0.8) -> bool:
    a = drive.cursor()
    time.sleep(seconds)
    return abs(drive.cursor()[0] - a[0]) < 4 and abs(drive.cursor()[1] - a[1]) < 4


def cursor_locked() -> bool:
    import ctypes.wintypes as wt
    r = wt.RECT()
    user32.GetClipCursor(ctypes.byref(r))
    return (r.right - r.left) <= 2 and (r.bottom - r.top) <= 2


def ask_answer(sess, url, model, goal, shot_b64) -> str:
    body = {"model": model, "temperature": 0.1, "max_tokens": 160,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot_b64}},
                {"type": "text", "text": f"사용자 질문: {goal}\n화면에 보이는 내용만 근거로, 질문에 대한 답을 한국어 1~2문장으로만 써. "
                                         "다른 말 없이 답만."}]}]}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=30)
    r.raise_for_status()
    return (r.json()["choices"][0]["message"]["content"] or "").strip()


def ask_planner(sess, url, model, goal, shot_b64, history, keys_only=False, system=SYSTEM):
    """system 은 한 판 동안 글자 하나 안 바뀌게 둔다(안내서·스킬 포함) -> vLLM 앞부분 캐시가 맞아 빨라진다.
    매번 바뀌는 것(커서 잠김, 지시, 기록)은 그림 뒤 user 글에만 넣는다."""
    hist = "\n".join(history[-8:]) or "(none yet)"
    body = {"model": model, "temperature": 0.1, "max_tokens": 200,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": [
                             {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot_b64}},
                             {"type": "text", "text": f"Goal (from the user, Korean): {goal}\nYour last steps:\n{hist}"
                                                      + (KEYS_ONLY if keys_only else "")}]}]}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=30)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"] or ""
    i = text.find("{")
    if i < 0:
        raise ValueError(f"no JSON: {text[:200]}")
    return json.JSONDecoder().raw_decode(text[i:])[0]  # 모델이 JSON을 두 개 붙여 내도 첫 것만


def locate(sess, url, shot_b64, target):
    body = {"model": "ground", "temperature": 0, "max_tokens": 30,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot_b64}},
                {"type": "text", "text": f"Locate the UI element for: {target}\n"
                                         "Answer with the center point as (x, y) on a 0-1000 scale."}]}]}
    r = sess.post(url, json=body, timeout=15)
    r.raise_for_status()
    out = r.json()["choices"][0]["message"]["content"] or ""
    m = re.search(r"(\d+)\s*,\s*(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def hold_key(combo: str, hold: float = 0.1) -> bool:
    """게임(Unity)은 한 프레임 안에 눌렀다 뗀 키를 놓친다: 100ms 눌렀다 뗀다."""
    parts = [x.strip().lower() for x in combo.replace(" ", "").split("+") if x.strip()]
    vks = []
    for x in parts:
        if x in drive.VK:
            vks.append(drive.VK[x])
        elif len(x) == 1:
            vks.append(ord(x.upper()))
        else:
            return False
    drive._send(*[drive._key(v, user32.MapVirtualKeyW(v, 0)) for v in vks])
    time.sleep(hold)
    drive._send(*[drive._key(v, user32.MapVirtualKeyW(v, 0), 2) for v in reversed(vks)])
    return True


def changed(a: Image.Image, b: Image.Image) -> float:
    """두 화면이 얼마나 달라졌는지 (0~1)."""
    sa, sb = a.convert("L").resize((96, 54)), b.convert("L").resize((96, 54))
    diff = ImageChops.difference(sa, sb).point(lambda v: 255 if v > 24 else 0)
    return sum(diff.getdata()) / 255 / (96 * 54)


SKILLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
STOP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "STOP")  # 이 파일이 생기면 곱게 멈추고 스킬 정리까지 함


def skill_path(app: str) -> str:
    return os.path.join(SKILLS_DIR, re.sub(r"[^\w]+", "_", app.strip().lower()) + ".md")


def load_skill(app: str) -> str:
    try:
        with open(skill_path(app), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def load_guide(app: str) -> str:
    """사람이 쓴 고정 안내서 (skills/<앱>_guide.md). 자동 학습(learn_skill)은 이 파일을 건드리지 않는다."""
    p = skill_path(app)[:-3] + "_guide.md"
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def build_system(guide: str, skill: str) -> str:
    parts = [SYSTEM]
    if guide:
        parts.append("App guide (written by the user, trust it):\n" + guide)
    if skill:
        parts.append("Skill file (lessons from earlier sessions):\n" + skill)
    return "\n\n".join(parts)


def verify(sess, url, model, goal, shot_b64, history, why: str) -> dict:
    """느린 검사관: 생각 모드로 화면을 보고 '정말 끝났나 / 막혔으면 다음엔 뭘 할까'를 JSON 으로 답한다.
    (MiniSkydive 의 LOW_THINK_REFLECT 를 옮김. 빠른 손이 '끝'이라 하거나 같은 동작을 되풀이할 때만 부른다.)"""
    hist = "\n".join(history[-14:]) or "(none)"
    body = {"model": model, "temperature": 0.2, "max_tokens": 2500, "reasoning_effort": "low",
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot_b64}},
                {"type": "text", "text":
                    f"You check the work of a fast PC-control agent. Why you are called: {why}.\n"
                    f"User goal (Korean): {goal}\nRecent steps (action -> screen change):\n{hist}\n\n"
                    "Look at the screenshot. Be strict: the goal is complete only if the screen proves it. "
                    "If not complete, give a concrete different next plan (which keys/clicks, in 1-3 short steps), "
                    "avoiding what the recent steps already tried without effect.\n"
                    'Reply with ONLY JSON: {"complete": true|false, "reason": "<short English>", '
                    '"next_plan": "<short English plan or empty>", "say": "<1 short Korean sentence for the user>"}'}]}]}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=90)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"] or ""
    i = text.find("{")
    if i < 0:
        raise ValueError(f"no JSON: {text[:200]}")
    return json.JSONDecoder().raw_decode(text[i:])[0]


def mark_click(img: Image.Image, x: int, y: int) -> Image.Image:
    """지난 클릭이 떨어진 곳에 빨간 십자를 그린 사본 (모델이 빗나간 걸 보고 고치게)."""
    from PIL import ImageDraw
    im = img.copy()
    dr = ImageDraw.Draw(im)
    s = max(10, im.width // 90)
    w = max(3, im.width // 400)
    dr.line((x - s, y, x + s, y), fill=(255, 0, 0), width=w)
    dr.line((x, y - s, x, y + s), fill=(255, 0, 0), width=w)
    dr.ellipse((x - s // 2, y - s // 2, x + s // 2, y + s // 2), outline=(255, 0, 0), width=max(2, w - 1))
    return im


def learn_skill(sess, url, model, app: str, old: str, goals: list[str], log: list[str]) -> str | None:
    """한 판의 기록에서 배운 요령을 Qwen4 가 스킬 파일로 다시 쓴다 (20줄 이하, 확인된 것만)."""
    prompt = (
        f"You maintain a short skill file for operating the app '{app}' with key presses and clicks.\n"
        + ("The user's app guide below is authoritative: never write a lesson that contradicts it.\n---\n"
           + load_guide(app) + "\n---\n" if load_guide(app) else "") +
        "Current skill file:\n---\n" + (old or "(empty)") + "\n---\n"
        "Goals this session: " + " / ".join(goals) + "\n"
        "Step log of this session (action -> how much the screen changed):\n" + "\n".join(log[-80:]) + "\n\n"
        "Rewrite the skill file in English markdown, max 20 bullet lines, keeping still-valid old lines. "
        "Add only lessons the log supports: which keys/clicks worked, which did nothing, traps "
        "(e.g. a key that opens an unwanted menu), loops to avoid, how to read the screen. "
        "No speculation. A long run of waits or repeated actions with no screen change is a FAILURE to avoid, "
        "never a lesson to wait more. Never write pixel coordinates (layouts move). Output only the file content.")
    body = {"model": model, "temperature": 0.2, "max_tokens": 900,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": prompt}]}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=60)
    r.raise_for_status()
    text = (r.json()["choices"][0]["message"]["content"] or "").strip()
    text = re.sub(r"^```\w*\n|\n```$", "", text).strip()
    text = re.sub(r"(?m)^\s*(---|```\w*)\s*$\n?", "", text).strip()  # 모델이 붙인 구분선·코드 울타리 제거
    if len(text) < 40:
        return None
    os.makedirs(SKILLS_DIR, exist_ok=True)
    p = skill_path(app)
    if os.path.exists(p):
        os.replace(p, p + f".{int(time.time())}.bak")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return p


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # 모델이 중국어를 섞어도 출력에서 죽지 않게
    ap = argparse.ArgumentParser()
    ap.add_argument("goal", nargs="?", default="", help="첫 지시 (--voice 면 비워도 됨: 말로 시작)")
    ap.add_argument("--app", required=True)
    ap.add_argument("--model", default="qwen4-35b-a3b-balanced")
    ap.add_argument("--steps", type=int, default=40)
    ap.add_argument("--seconds", type=float, default=180)
    ap.add_argument("--hint", default="", help="이번만 쓸 요령 (영어). 스킬 파일에 더해짐")
    ap.add_argument("--voice", action="store_true", help="마이크로 계속 듣고, 새 말이 오면 바로 지시를 바꿈")
    ap.add_argument("--no-learn", action="store_true", help="끝나고 스킬 파일을 고치지 않음")
    ap.add_argument("--no-send", default="", metavar="MESSAGE",
                    help="메신저에 이 글을 쓰기만 하고 보내지 않기: 이 글을 입력한 뒤의 Enter·전송 클릭을 막음")
    args = ap.parse_args()

    purl = planner_url()
    gurl = GROUND_URL or re.sub(r":\d+/v1/?$", ":8446/v1", purl.rstrip("/")) + "/chat/completions"
    hwnd = find_window(args.app)
    rect = monitor_rect(hwnd)
    L, T, R, B = rect
    app_pid = pid_of(hwnd)
    stop = threading.Event()
    ov = Overlay(on_stop=stop.set)
    skill = load_skill(args.app)
    guide = load_guide(args.app)
    system = build_system(guide, skill)  # 한 판 내내 같은 글자 -> 캐시
    print(f"[스킬] {skill_path(args.app)} ({len(skill.splitlines())}줄)" if skill else "[스킬] 아직 없음 - 이번 판에서 배움")
    if guide:
        print(f"[안내서] {len(guide.splitlines())}줄 읽음")
    last_click = None  # 지난 클릭의 화면 안 좌표 (빨간 십자용)
    rejects = 0  # 검사관이 '아직 아님'이라 한 횟수
    last_check = -99  # 마지막으로 검사관을 부른 걸음
    last_learn = 0  # 마지막으로 스킬을 중간 저장한 걸음
    learned = {"skill": skill}

    def _learn_bg(snap: list[str]) -> None:
        try:
            p = learn_skill(requests.Session(), purl, args.model, args.app, learned["skill"], goals, snap)
            if p:
                learned["skill"] = load_skill(args.app)  # 다음 중간 저장은 새 파일을 바탕으로 (system 은 캐시 때문에 그대로)
            print(f"[스킬] 중간 저장: {p}" if p else "[스킬] 중간 저장: 바꿀 내용 없음")
        except Exception as e:  # noqa: BLE001
            print(f"[스킬] 중간 저장 실패: {e}")
    listener = None
    if args.voice:
        from voice import Listener, is_stop
        listener = Listener(on_level=ov.level, on_listening=lambda: ov.state("listening"))
    goal = args.goal
    goals = [goal] if goal else []
    if goal:
        ov.user(goal)
    sess = requests.Session()
    history: list[str] = []
    log: list[str] = []
    start = time.time()
    prev = None
    step = 0
    typed_msg = False
    omnibox_open = False  # 크롬: Ctrl+L 뒤 주소창 추천 목록이 펼쳐진 상태
    seen_wins: set[int] = set()
    paused = not goal

    def ctx() -> str:
        extra = "Hints: " + args.hint if args.hint else ""  # 안내서·스킬은 system 에 (캐시)
        rule = (f"\nType '{args.no_send}' into the chat input but NEVER send it: after typing it, reply done "
                "(enter is allowed earlier, e.g. to open a chat from search)." if args.no_send else "")
        return goal + rule + ("\n" + extra if extra else "")

    try:
        while step < args.steps and time.time() - start < args.seconds:
            if stop.is_set() or stop_keys_down() or os.path.exists(STOP_FILE):
                ov.bot("멈췄어요.")
                try:
                    os.remove(STOP_FILE)
                except OSError:
                    pass
                break
            # ── 판 도중에도 100걸음마다 배운 요령을 스킬 파일에 저장 (강제로 꺼져도 남게) ──
            if not args.no_learn and step and step % 100 == 0 and len(log) >= 20 and step != last_learn:
                last_learn = step
                snap = list(log)
                threading.Thread(target=lambda s=snap: _learn_bg(s), daemon=True).start()
            # ── 말 끼어들기: 새 말이 오면 이전 지시는 버리고 바로 따른다 ──
            if listener:
                for t in listener.drain():
                    ov.user(t)
                    if is_stop(t):
                        print(f"[음성] '{t}' -> 멈춤 (새 지시를 기다림)")
                        ov.state("paused", "멈춤")
                        ov.bot("멈췄어요. 다음 지시를 말씀해 주세요.")
                        paused = True
                        continue
                    print(f"[음성] 새 지시: {t}")
                    goal, paused = t, False
                    goals.append(t)
                    history.append(f"USER NEW INSTRUCTION: {t} (previous goal dropped)")
            if paused:
                if not listener:
                    break
                time.sleep(0.15)
                continue
            step += 1
            unstick()
            if "kakao" in args.app.lower():
                hide_stale_tips(app_pid)
            if not user32.IsWindowVisible(hwnd):  # Esc 등으로 숨은 창(카톡) 되살리기
                user32.ShowWindow(hwnd, 5)
            if pid_of(user32.GetForegroundWindow()) != app_pid:  # 다른 프로그램이 앞이면 대상 앱을 다시 앞으로
                drive.front(hwnd)
                if "vampire" not in args.app.lower():
                    user32.ClipCursor(None)  # 앞서 게임이 잠가 둔 커서 풀기
                time.sleep(0.35)  # 앞으로 온 창이 다 그려진 뒤에 찍는다  # (같은 앱의 새 창 - 카톡 채팅창 등 - 은 그대로 둔다)
            fg = user32.GetForegroundWindow()
            if fg != hwnd and pid_of(fg) == app_pid and fg not in seen_wins:  # 같은 앱의 새 창(카톡 채팅방 등)
                seen_wins.add(fg)
                import ctypes.wintypes as wt
                r = wt.RECT()
                user32.GetWindowRect(fg, ctypes.byref(r))
                w, h_ = r.right - r.left, r.bottom - r.top
                if monitor_rect(fg) != rect and w < R - L:  # 다른 모니터에 열렸으면 대상 앱 옆으로 끌어온다
                    m = wt.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(m))
                    nx = m.left - w - 8 if m.left - w - 8 >= L else min(m.right + 8, R - w)
                    user32.SetWindowPos(fg, 0, nx, max(T, m.top), 0, 0, 0x0001 | 0x0004)  # NOSIZE|NOZORDER
                drive.front(fg)
                time.sleep(0.35)
                t = ctypes.create_unicode_buffer(80)
                user32.GetWindowTextW(fg, t, 80)
                if history:
                    history[-1] += f" -> a new window '{t.value}' opened and is now in front"
                print(f"  (새 창 '{t.value}' 을 앞으로)")
            shot = ImageGrab.grab(bbox=rect, all_screens=True)
            if prev is not None and history:
                ch = changed(prev, shot)
                if ch < 0.01 and history[-1].startswith("click"):  # 입력칸 클릭은 화면이 거의 안 바뀐다
                    note = (f" -> screen changed {ch:.0%} (normal for a text box: it is focused now - "
                            "type next, do not click it again)")
                else:
                    note = f" -> screen changed {ch:.0%}" + (" (NOTHING happened)" if ch < 0.01 else "")
                history[-1] += note
                if log:
                    log[-1] += note
            b64 = jpeg_b64(mark_click(shot, *last_click) if last_click else shot)
            last_click = None
            # ── 막힘 감지: 최근 3걸음이 모두 화면을 못 바꿨으면 검사관에게 새 계획을 받는다 ──
            acts = [h.split(" ->")[0].split(" (")[0] for h in history[-4:] if not h.startswith(("CHECKER", "USER"))]
            pcts = [int(m.group(1)) for h in history[-4:] for m in [re.search(r"screen changed (\d+)%", h)] if m]
            same4 = (len(acts) == 4 and len(set(acts)) == 1  # 같은 동작 4번 연속, 화면은 조금씩만 바뀜 = 막힌 것
                     and len(pcts) == 4 and max(pcts) < 5)  # (카드 4장을 enter 로 연달아 내는 건 화면이 크게 바뀜)
            if ((len(history) >= 3 and all("NOTHING" in h for h in history[-3:])) or same4) and step - last_check >= 5:
                last_check = step
                ov.state("thinking", "막혀서 다시 생각 중")
                try:
                    v = verify(sess, purl, args.model, goal, b64, history,
                               ("the same action was repeated 4 times in a row" if same4 else
                                "the last 3 actions changed nothing") + " (stuck). App guide:\n" + guide[:2500])
                    plan = v.get("next_plan") or ""
                    print(f"#{step} 검사관(막힘): {v.get('reason')} -> {plan}")
                    if v.get("say"):
                        ov.bot(v["say"])
                    history.append(f"CHECKER: you are stuck. {v.get('reason')}. NEW PLAN: {plan}")
                    log.append(history[-1])
                except Exception as e:  # noqa: BLE001
                    print(f"#{step} 검사관 오류: {e}")
            t0 = time.perf_counter()
            ov.state("thinking", "생각 중")
            try:
                locked = cursor_locked()
                d = ask_planner(sess, purl, args.model, ctx(), b64, history, keys_only=locked, system=system)
            except (ValueError, requests.RequestException) as e:
                print(f"#{step} 두뇌 오류: {e}")
                time.sleep(0.5)
                continue
            t_plan = (time.perf_counter() - t0) * 1000
            act = (d.get("action") or "").lower()
            say = d.get("say") or ""
            ov.bot(say)
            line = f"#{step} 두뇌 {t_plan:.0f}ms {act} {d.get('target') or d.get('key') or d.get('text') or ''} | {say}"
            if act == "done" and re.search(r"알려|뭐야|무엇|요약|설명", goal) and not re.search(r"[은는]\s|입니다\.", say[8:]):
                try:  # 끝낼 때 답을 약속만 하고 말하지 않으면, 화면을 보고 답만 다시 묻는다
                    ans = ask_answer(sess, purl, args.model, goal, b64)
                    if ans:
                        say = ans
                        ov.bot(say)
                        line += f" -> 답: {say}"
                except Exception as e:  # noqa: BLE001
                    line += f" (답 묻기 실패: {e})"
            if act == "done" and rejects < 3:
                ov.state("thinking", "정말 끝났는지 확인 중")
                try:
                    v = verify(sess, purl, args.model, goal, b64, history,
                               "the fast agent says the goal is done. App guide:\n" + guide[:2500])
                except Exception as e:  # noqa: BLE001
                    v = {"complete": True, "reason": f"checker error {e}"}
                if not v.get("complete"):
                    rejects += 1
                    plan = v.get("next_plan") or ""
                    print(line + f" | 검사관: 아직 아님 ({v.get('reason')}) -> {plan}")
                    if v.get("say"):
                        ov.bot(v["say"])
                    history.append(f"done -> REJECTED by checker: {v.get('reason')}. NEXT: {plan}")
                    log.append(history[-1])
                    continue
                line += f" | 검사관 확인: {v.get('reason')}"
            if act == "done":
                print(line)
                ov.state("done", "끝")
                if listener:
                    paused = True  # 말로 다음 일을 시킬 수 있게 계속 듣는다
                    continue
                break
            if act in ("click", "double_click", "right_click") and re.match(
                    r"^\s*[\(\[<]?\s*\d+\s*,\s*\d+", str(d.get("target") or "")):
                print(line + " | 좌표 대신 이름으로 다시")
                history.append(f"{act} at numbers -> REJECTED: give target as a short description of the element, not numbers")
                continue
            if act == "click" and "chrome" in args.app.lower() and re.search(
                    r"address bar|url bar|omnibox|주소창", str(d.get("target") or ""), re.I):
                d = {"action": "key", "key": "ctrl+l", "say": say}  # 주소창 클릭은 자주 탭 줄에 떨어진다: Ctrl+L 이 확실
                act = "key"
                line += " -> ctrl+l 로 바꿈"
            if act in ("click", "double_click", "right_click") and re.search(
                    r"close button|\bX\b|닫기|minimi[sz]e|최소화|taskbar|작업 ?표시줄|start menu|시작 ?메뉴",
                    str(d.get("target") or ""), re.I) and not re.search(r"닫|close|최소화|작업 ?표시줄", goal):
                print(line + " | 지시에 없는 창 닫기·작업표시줄 클릭 막음")
                history.append(f"{act} '{d.get('target')}' -> BLOCKED: do not close, minimise or switch other windows; "
                               "work only inside the target app")
                continue
            if act in ("click", "double_click", "right_click") and locked:
                print(line + " | 커서가 잠겨 클릭 불가 -> 건너뜀")
                history.append(f"{act} -> impossible, the cursor is locked; use keys")
                log.append(history[-1])
                continue
            if act in ("click", "double_click", "right_click") and re.search(
                    r"\bad\b|advert|banner|광고|배너|sponsor", str(d.get("target") or ""), re.I):
                print(line + " | 광고 클릭 막음")
                history.append(f"{act} on an ad -> BLOCKED: never click ads or banners.")
                log.append(history[-1])
                continue
            if act in ("click", "double_click", "right_click") and args.no_send and typed_msg and re.search(
                    r"send|전송|보내", d.get("target") or "", re.I):
                print(line + " | 보내기 금지: 전송 버튼 클릭 막음")
                history.append(f"{act} send button -> BLOCKED: sending is forbidden. Reply done.")
                log.append(history[-1])
                continue
            if act in ("click", "double_click", "right_click") and "chrome" in args.app.lower() and omnibox_open:
                for _ in range(2):  # 주소창 추천 목록이 페이지 위를 덮고 있으면 클릭이 그 목록에 먹힌다: 먼저 닫는다
                    hold_key("esc", 0.05)
                time.sleep(0.15)
                omnibox_open = False
            if act in ("click", "double_click", "right_click"):
                t1 = time.perf_counter()
                p = locate(sess, gurl, b64, d.get("target") or "")
                t_g = (time.perf_counter() - t1) * 1000
                if not p:
                    print(line + f" | 위치 못 찾음 ({t_g:.0f}ms)")
                    history.append(f"{act} '{d.get('target')}' -> could not locate it")
                    log.append(history[-1])
                    continue
                x, y = L + p[0] * (R - L) // 1000, T + p[1] * (B - T) // 1000
                if "chrome" in args.app.lower() and not re.search(
                        r"address|url|tab|bookmark|toolbar|주소|탭|북마크", str(d.get("target") or ""), re.I):
                    import ctypes.wintypes as wt
                    wr = wt.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(wr))
                    if y < max(wr.top, T) + 90:  # 웹 페이지 안의 것을 찾는데 크롬 툴바(주소창)를 짚었으면 다시 찾는다
                        p2 = locate(sess, gurl, b64, "inside the web page content, below the browser address bar: "
                                    + str(d.get("target") or ""))
                        if p2:
                            x, y = L + p2[0] * (R - L) // 1000, T + p2[1] * (B - T) // 1000
                        if y < max(wr.top, T) + 90:
                            print(line + " | 주소창을 짚어서 취소")
                            history.append(f"{act} '{d.get('target')}' -> landed on the browser toolbar, not the page; "
                                           "describe the page element more exactly (e.g. 'YouTube search input box with text Search')")
                            continue
                ov.state("working", say[:20])
                try:
                    drive.glide(x, y)  # 동반자는 위 가운데에 고정 (따라 날면 클릭을 가로챔)
                except drive.UserTookOver:
                    if cursor_locked():  # 게임이 커서를 가운데에 잠근 것: 사람 손이 아님
                        print(line + " | 게임이 커서를 잠금 -> 키보드로")
                        history.append(f"{act} -> impossible, the cursor is locked; use keys")
                        log.append(history[-1])
                        continue
                    if cursor_still():  # 한 번 튄 것(페이지 이동 등): 사람이 계속 움직이는 게 아니면 다시 시도
                        print(line + " | 커서가 한 번 튐 -> 다시 시도")
                        history.append(f"{act} '{d.get('target')}' -> interrupted, retry")
                        continue
                    raise
                down, up = (0x8, 0x10) if act == "right_click" else (0x2, 0x4)
                hold, gap = (0.03, 0.05) if act == "double_click" else (0.06, 0.06)  # 더블클릭은 빠르게(카톡), 한 번은 길게(게임)
                for _ in range(2 if act == "double_click" else 1):
                    drive._send(drive._mouse(down))
                    time.sleep(hold)  # 게임은 한 프레임 안의 눌렀다-떼기를 놓친다
                    drive._send(drive._mouse(up))
                    time.sleep(gap)
                print(line + f" | 위치 {t_g:.0f}ms -> ({x},{y})")
                history.append(f"{act} '{d.get('target')}' at ({p[0]},{p[1]})")
                last_click = (x - L, y - T)
            elif act in ("open_url", "open_app"):
                arg = (d.get("text") or d.get("target") or "").strip()
                if act == "open_url" and not re.match(r"^https?://", arg):
                    arg = "https://" + arg
                ok = True
                try:
                    os.startfile(arg)  # 주소는 기본 브라우저 새 탭으로, 앱 이름은 Windows 가 찾아 실행
                except OSError as e:
                    ok = False
                    print(line + f" | 열기 실패: {e}")
                print(line)
                history.append(f"{act} {arg}" + ("" if ok else " -> FAILED to open"))
                time.sleep(1.2)  # 새 창이 뜰 시간
            elif act == "key" and args.no_send and typed_msg and "enter" in (d.get("key") or "").lower().replace("return", "enter"):
                print(line + " | 보내기 금지: Enter 막음")
                history.append("key enter -> BLOCKED: sending is forbidden. The text is typed; reply done.")
                log.append(history[-1])
                continue
            elif act == "key" and "kakao" in args.app.lower() and (d.get("key") or "").lower() in ("esc", "escape", "win", "alt+tab"):
                print(line + " | 카톡에서 금지된 키 막음")
                history.append(f"key {d.get('key')} -> BLOCKED: KakaoTalk is already open in front of you; look again.")
                log.append(history[-1])
                continue
            elif act == "key":
                kk = (d.get("key") or "").lower().replace(" ", "")
                if kk in ("ctrl+l", "f6", "alt+d"):
                    omnibox_open = True
                elif kk in ("enter", "return", "esc", "escape"):
                    omnibox_open = False
                ok = hold_key(d.get("key") or "")
                print(line)
                history.append(f"key {d.get('key')}" + ("" if ok else " (unknown key)"))
            elif act == "type":
                txt = d.get("text") or ""
                if args.no_send:
                    txt = txt.replace("\r", "").replace("\n", " ")  # 줄바꿈 = 보내기
                    if args.no_send.replace(" ", "") in txt.replace(" ", "") and user32.GetForegroundWindow() != hwnd:
                        typed_msg = True  # 메인 목록(검색칸)이 아니라 채팅방 창에 썼을 때만 보내기 금지 시작
                drive.type_text(txt)
                print(line)
                history.append(f"type {d.get('text')!r}")
            elif act == "wait" and len(history) >= 2 and all(
                    h.startswith("wait") and "NOTHING" in h for h in history[-2:]):
                print(line + " | 기다리기 그만: 직접 움직임")
                history.append("wait -> BLOCKED: you already waited twice with no change. The screen is NOT loading; act now.")
                continue
            else:  # wait
                s = min(3.0, max(0.3, float(d.get("seconds") or 1)))
                ov.state("waiting", "기다리는 중")
                print(line + f" ({s}s)")
                time.sleep(s)
                history.append(f"wait {s}s")
            log.append(f"[{say}] {history[-1]}")
            prev = shot
            time.sleep(0.25)  # 화면이 반응할 시간
    except drive.UserTookOver:
        print("사람이 마우스를 움직여 멈춤")
        ov.state("paused", "멈춤")
        ov.bot("직접 조작하셔서 멈췄어요.")
    finally:
        print(f"끝: {step}걸음, {time.time() - start:.0f}초")
        if not args.no_learn and len(log) >= 5:
            ov.state("thinking", "배운 점 정리 중")
            ov.bot("이번 판에서 배운 요령을 정리하고 있어요.")
            try:
                p = learn_skill(sess, purl, args.model, args.app, learned["skill"], goals, log)
                print(f"[스킬] 갱신: {p}" if p else "[스킬] 바꿀 내용 없음")
            except Exception as e:  # noqa: BLE001
                print(f"[스킬] 정리 실패: {e}")
        time.sleep(2.0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
