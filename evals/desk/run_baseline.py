"""기준 방식(일반 컴퓨터 유즈)으로 데스크 과제 실행: 스크린샷 1장 → 두뇌가 동작 1개 → 실행 → 반복.

딥다이브와 같은 모델을 쓴다: 두뇌 Muse(planner_url, 생각 low), 클릭 위치는 UI-Venus(:8446).
생각하는 동안 아무것도 안 하고, 미리 생각·스트리밍·스킬·도구(python, ui) 없음.
usage: python run_baseline.py <ptt 폴더> [과제 번호...]
기록: runs/baseline_<날짜>.jsonl (run_deepdive.py 와 같은 칸)
"""
from __future__ import annotations

import base64
import ctypes
import datetime
import io
import json
import os
import re
import sys
import time

import requests
from PIL import Image, ImageGrab

HERE = os.path.dirname(os.path.abspath(__file__))
PTT = sys.argv[1]
sys.path[:0] = [HERE, PTT, os.environ.get("MOTOR_DIR", r"D:\freefall\motor")]
import drive  # noqa: E402
import setup_desk  # noqa: E402
import tools  # noqa: E402
from run_deepdive import close_new, fg_title, wins  # noqa: E402
from run_motor import planner_url  # noqa: E402
from tasks import TASKS  # noqa: E402

u = ctypes.windll.user32
TIMEOUT = float(os.environ.get("DESK_TIMEOUT", "240"))
MAX_STEPS = int(os.environ.get("DESK_MAX_STEPS", "30"))
SEE = (1280, 720)
SYSTEM = (
    "You control a Windows PC for the user. Each turn you get the user's task, the actions you already took, "
    "and a screenshot of the monitor in front. Reply with exactly ONE action line and nothing else:\n"
    "click <short description of the element to click>\n"
    "double_click <description>\n"
    "type \"<text>\"   (types at the keyboard focus; \\n for Enter)\n"
    "key <combo>   (e.g. enter, ctrl+s, alt+f4, ctrl+h)\n"
    "open <app name, file path or URL>\n"
    "scroll up|down\n"
    "say \"<Korean words to the user>\"   (answers and progress)\n"
    "done\n"
    "Answer questions with say before done. Use full paths when saving files."
)


def monitor_rect() -> tuple[int, int, int, int]:
    """맨 앞 창이 있는 모니터 (없으면 주 모니터)."""
    import ctypes.wintypes as wt

    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    hm = u.MonitorFromWindow(u.GetForegroundWindow(), 1)
    mi = MI()
    mi.cbSize = ctypes.sizeof(MI)
    u.GetMonitorInfoW(hm, ctypes.byref(mi))
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def b64(img: Image.Image) -> str:
    b = io.BytesIO()
    img.convert("RGB").resize(SEE, Image.BILINEAR).save(b, "JPEG", quality=80)
    return base64.b64encode(b.getvalue()).decode()


def brain(sess, task: str, history: list[str], shot: str) -> str:
    hist = "\n".join(history[-12:]) or "(none yet)"
    body = {"model": "m", "temperature": 0, "max_tokens": 900, "reasoning_effort": "low",
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": [
                             {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot}},
                             {"type": "text", "text": f"Task: {task}\nActions so far:\n{hist}\nYour next ONE action:"}]}]}
    r = sess.post(planner_url().rstrip("/") + "/chat/completions", json=body, timeout=180)
    r.raise_for_status()
    out = (r.json()["choices"][0]["message"].get("content") or "").strip()
    return parse_action(out)


ACT_RE = re.compile(r"(?:^|(?<=[\s.。!?:\-]))(double_click|click|type|key|open|scroll|say|done)\b(.*)", re.S)


def parse_action(out: str) -> str:
    """Muse 는 설명 글 뒤에 동작을 붙여 쓰기도 함('…열게요.open calc'): 마지막 동작 낱말부터 그 줄 끝까지를 동작으로.
    동작 낱말이 없으면 사용자에게 하는 말(say)로 본다. 기준 방식이 형식 때문에 손해 보지 않게."""
    found = None
    for line in out.splitlines():
        for m in ACT_RE.finditer(line.strip().lstrip("-").strip()):
            found = (m.group(1) + m.group(2)).strip()
    if found:
        return found
    text = " ".join(out.split())
    return f'say "{text}"' if text else "done"


def locate(sess, shot: str, target: str):
    gurl = re.sub(r":\d+/v1/?$", ":8446/v1", planner_url().rstrip("/")) + "/chat/completions"
    body = {"model": "ground", "temperature": 0, "max_tokens": 30,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot}},
                {"type": "text", "text": f"Locate the UI element for: {target}\n"
                                         "Answer with the center point as (x, y) on a 0-1000 scale."}]}]}
    r = sess.post(gurl, json=body, timeout=20)
    r.raise_for_status()
    m = re.search(r"(\d+)\s*,\s*(\d+)", r.json()["choices"][0]["message"]["content"] or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def act(sess, line: str, shot: str, rect) -> str:
    head = line.split(None, 1)[0].lower() if line else "done"
    arg = line[len(head):].strip()
    unq = arg[1:-1] if len(arg) >= 2 and arg[0] == arg[-1] == '"' else arg
    if head in ("click", "double_click"):
        p = locate(sess, shot, unq)
        if not p:
            return "could not find it on screen"
        x = rect[0] + p[0] * (rect[2] - rect[0]) // 1000
        y = rect[1] + p[1] * (rect[3] - rect[1]) // 1000
        drive.click(x, y, double=head == "double_click")
        return "clicked"
    if head == "type":
        drive.type_text(unq.replace("\\n", "\n"))
        return "typed"
    if head == "key":
        return "pressed" if drive.key(arg) else "unknown key"
    if head == "open":
        return tools.open_thing(unq)
    if head == "scroll":
        drive.scroll(u.GetForegroundWindow(), arg or "down")
        return "scrolled"
    if head == "say":
        return "said"
    return "unknown action"


def run_one(sess, n: int) -> dict:
    text, check, cat = TASKS[n]
    setup_desk.reset(hwp=False)
    before = wins()
    t0 = time.time()
    history, said, calls, acts, done = [], [], 0, 0, False
    while time.time() - t0 < TIMEOUT and calls < MAX_STEPS:
        rect = monitor_rect()
        shot = b64(ImageGrab.grab(bbox=rect, all_screens=True))
        calls += 1
        try:
            line = brain(sess, text, history, shot)
        except Exception as e:  # noqa: BLE001
            history.append(f"(brain error {e!r})")
            continue
        if line.lower().startswith("done"):
            done = True
            break
        if line.lower().startswith("say"):
            said.append(line[3:].strip().strip('"'))
        try:
            res = act(sess, line, shot, rect)
        except Exception as e:  # noqa: BLE001
            res = f"error {e!r}"
        acts += line.lower().split(None, 1)[0] != "say"
        history.append(f"{line}  -> {res}")
        print(f"   [{n}] {line[:90]}  -> {res}", flush=True)
        time.sleep(0.8)  # 화면이 바뀔 시간
    secs = time.time() - t0
    time.sleep(1.5)
    ctx = {"said": " ".join(said), "windows": wins(), "fg": fg_title()}
    try:
        ok, note = check(ctx)
    except Exception as e:  # noqa: BLE001
        ok, note = False, f"채점 오류: {e!r}"
    close_new(before)
    return dict(task=n, mode="baseline", cat=cat, ok=bool(ok), secs=round(secs, 2), actions=acts, brain_calls=calls,
                interventions=0, first_act=None, timed_out=not done, note=(note + ("" if done else "  (끝 못 냄)"))[:200])


def main() -> None:
    sel = [int(x) for x in sys.argv[2:]] or sorted(TASKS)
    os.makedirs(os.path.join(HERE, "runs"), exist_ok=True)
    rec = os.path.join(HERE, "runs", f"baseline_{datetime.date.today():%Y%m%d}.jsonl")
    setup_desk.reset(hwp=True)
    sess = requests.Session()
    for n in sel:
        row = run_one(sess, n)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        with open(rec, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        time.sleep(2)


if __name__ == "__main__":
    main()
