"""Q다이브 지휘자: 채팅창(글 지시) + 큰 지시를 단계로 나눠 차례로 실행·확인.

  python agent.py                 # 채팅창을 띄우고 지시를 기다림
  python agent.py "크롬에서 뱀파이어 크롤러 검색하고 게임 열어서 깨봐"

- 지시 받기 : 채팅창 입력, 또는 inbox.txt 에 한 줄 추가 (음성 도우미·다른 프로그램도 여기로 보낼 수 있음)
- 나누기   : Qwen4 가 화면·열린 창 목록을 보고 단계 목록(JSON)을 만든다
- 실행     : 단계마다 (1) 이미 된 일인지 확인 → (2) 앱 열기/주소 열기 → (3) 필요하면 qdive2 로 화면 조작
             → (4) Qwen4 가 화면으로 끝났는지 확인. 실패하면 남은 단계를 다시 계획 (최대 3번)
- 새 지시가 오면 지금 하던 일을 멈추고 새 지시를 따른다
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "D:/freefall/ptt")

import requests  # noqa: E402
from PIL import ImageGrab  # noqa: E402

import drive  # noqa: E402
from ptt import _app_windows  # noqa: E402
from run_motor import planner_url  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
INBOX = os.path.join(HERE, "inbox.txt")
STOP_FILE = os.path.join(HERE, "STOP")
HAND_LOCK = os.path.join(HERE, "hand.lock")  # 손(qdive2)은 한 번에 하나만: 두 손이 같은 게임을 동시에 누르면 판이 망가진다


def _alive(pid: int) -> bool:
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259  # STILL_ACTIVE


def other_hand() -> int:
    try:
        pid = int(open(HAND_LOCK).read().strip() or 0)
    except (OSError, ValueError):
        return 0
    return pid if pid and pid != os.getpid() and _alive(pid) else 0
MODEL = "qwen4-35b-a3b-balanced"
LEFT = (0, 0, 1920, 1080)  # 주 모니터 (작업 화면). 채팅창은 오른쪽 모니터에 둔다

VC_GOAL = ("광폭의 숲(난이도 3) 판을 5층 보스까지 깨 줘. 층과 체력은 화면 숫자를 믿어. 체력이 절반 아래면 해골 적 칸을 피하고 "
           "보물상자·? 이벤트로 회복을 찾은 뒤 출구로 가. 층 보스는 체력이 충분할 때만. 0비용 회복 카드는 뽑힌 턴에 바로 써. "
           "닿지 못한 목표는 다시 고르지 마. 던전 안에서는 esc 를 누르지 마. 마을에 있으면 세계 지도에서 위쪽 줄을 '광기의 숲'에 "
           "맞추고 s s 로 3 광폭의 숲 → enter 로 새 판을 시작해.")

# 앱별 정보: 창을 찾을 exe 이름, 여는 방법, qdive2 추가 옵션
APPS = {
    "chrome": {"launch": "chrome", "flags": []},
    "Vampire Crawlers": {"launch": "steam://rungameid/3265700",
                         "flags": ["--zoom", "0.508,0.708,0.732,0.991", "--goto", "--keys-only", "--vc-guard", "--combo",
                                   "--battle-keys", "enter,d,space"],
                         "goal_hint": VC_GOAL},
    "notepad": {"launch": "notepad", "flags": []},
    "KakaoTalk": {"launch": "", "flags": []},
}

PLAN_SYS = """You split a user's PC instruction (Korean) into a short ordered list of steps for a Windows PC agent.
You see the current main screen and the list of open windows. Reply with ONE JSON object only:
{"steps": [{"title": "<short Korean step name>",
            "app": "<window exe: chrome | Vampire Crawlers | notepad | KakaoTalk | other exe name>",
            "launch": "<optional: URL or program to open first, or empty>",
            "type": "<optional: text to type straight into the app (its window is brought to front; the caret must already be in the right box, e.g. a fresh Notepad). Use it instead of goal for plain typing>",
            "goal": "<Korean sub-goal for the screen-controlling hand, or empty if 'launch' alone finishes the step>",
            "check": "<Korean: what the screen must show when this step is done>",
            "seconds": <time limit for the hand, 60-3600>,
            "skip_if_done": <true if the step may be skipped when the screen already shows its check (e.g. game already running); false when the user wants something NEW or typing/sending must happen anyway>,
            "long": <true for open-ended work like playing/clearing a game, else false>}]}
Rules:
- One action per step, in order. 2-8 steps. Do not add steps the user did not ask for.
- Web search: launch "https://www.google.com/search?q=<words>" (YouTube: "https://www.youtube.com/results?search_query=<words>") with app "chrome" and EMPTY goal - opening the URL is the whole step.
- Vampire Crawlers (the user may call it 크롤러/뱀파이어 크롤러/게임): app "Vampire Crawlers", launch "steam://rungameid/3265700". Starting it, pressing play/continue, and getting into the dungeon is one step (goal e.g. "타이틀 화면이면 플레이/계속을 눌러 던전이나 마을까지 들어가"); clearing/playing the game is a separate final step with seconds 3600.
- Opening/starting/entering an app or game is skip_if_done true unless the user explicitly asks for a NEW window.
- Use goal only when the screen must be clicked/typed; keep each goal concrete (what to press or reach).
- Write title/goal/check in KOREAN only (never Chinese or English).
- For a long step (play/clear a game) set "long": true and make check the FINAL success screen (e.g. "승리/클리어 화면이 보인다"), never just "game is in progress".
- check must be visible on screen (e.g. "크롬에 '뱀파이어 크롤러' 검색 결과가 보인다").
"""

VERIFY_SYS = """You check whether a step of a PC task is already done, by looking at the screen.
Reply with ONE JSON object only: {"done": true|false, "why": "<short Korean reason>"}.
Be strict: done only if the screen clearly shows the check condition."""


def b64(img, size=(1280, 720)) -> str:
    b = io.BytesIO()
    img.convert("RGB").resize(size).save(b, "JPEG", quality=80)
    return base64.b64encode(b.getvalue()).decode()


def ask(sess, url, system, text, img, effort="low", max_tokens=4000) -> dict:
    try:
        return _ask(sess, url, system, text, img, effort, max_tokens)
    except ValueError:  # 생각이 길어 답이 잘린 경우 한 번 더 (여유 두 배)
        return _ask(sess, url, system, text, img, effort, max_tokens * 2)


def _ask(sess, url, system, text, img, effort, max_tokens) -> dict:
    content = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64(img)}},
               {"type": "text", "text": text}]
    body = {"model": MODEL, "temperature": 0.2, "max_tokens": max_tokens, "reasoning_effort": effort,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=180)
    r.raise_for_status()
    j = r.json()
    msg = j["choices"][0]["message"]
    out = (msg.get("content") or "").split("</think>")[-1]
    i = out.find("{")
    rz = msg.get("reasoning_content") or msg.get("reasoning") or ""
    if i < 0 and rz:  # 서버가 답 JSON 을 '생각' 칸에 넣어 보내는 경우: 생각 끝쪽의 JSON 을 쓴다
        dec = json.JSONDecoder()
        for k in [m.start() for m in re.finditer(r'\{"', rz)]:
            try:
                obj, end = dec.raw_decode(rz[k:])
            except ValueError:
                continue
            if isinstance(obj, dict) and (("steps" in obj) or ("done" in obj)) and not rz[k + end:].strip():
                return obj
    if i < 0:
        raise ValueError(f"no JSON (finish={j['choices'][0].get('finish_reason')}, usage={j.get('usage', {}).get('completion_tokens')}, "
                         f"reasoning={len(rz)}): {out[:200]!r} {rz[-200:]!r}")
    return json.JSONDecoder().raw_decode(out[i:])[0]


def open_windows() -> list[str]:
    user32 = ctypes.windll.user32
    titles: list[str] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def enum(h, _):
        if user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) > 0:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(h, buf, 256)
            t = buf.value.strip()
            if t and t not in titles and t not in ("Program Manager",):
                titles.append(t)
        return True
    user32.EnumWindows(enum, 0)
    return titles[:25]


def hand_url(purl: str) -> str:
    try:
        txt = open(os.path.expanduser("~/.config/freefall/config.toml"), encoding="utf-8").read()
        m = re.search(r"https://[a-z0-9.-]+", txt)
        if m:
            return m.group(0) + ":8450/v1"
    except OSError:
        pass
    return ""


class Agent:
    def __init__(self, ui: "Chat"):
        self.ui = ui
        self.purl = planner_url()
        self.hurl = hand_url(self.purl)
        self.sess = requests.Session()
        self.inq: queue.Queue[str] = queue.Queue()
        self.cancel = threading.Event()
        self.proc: subprocess.Popen | None = None
        self.target: dict[str, int] = {}  # 앱 → 이번 지시에서 연(또는 쓰는) 창
        self.max_game_seconds = float(os.environ.get("QDIVE_MAX_GAME_SECONDS", "3600"))

    # ── 지시 받기 ──
    def submit(self, text: str):
        text = text.strip()
        if not text:
            return
        self.ui.post("나", text)
        if self.proc and self.proc.poll() is None or not self.inq.empty():
            self.ui.post("Q다이브", "새 지시 → 하던 일을 멈춥니다")
        self.cancel.set()
        self.inq.put(text)
        threading.Thread(target=self.stop_hand, daemon=True).start()

    def watch_inbox(self):
        pos = os.path.getsize(INBOX) if os.path.exists(INBOX) else 0
        while True:
            time.sleep(0.5)
            try:
                size = os.path.getsize(INBOX)
            except OSError:
                continue
            if size < pos:
                pos = 0
            if size > pos:
                with open(INBOX, encoding="utf-8") as f:
                    f.seek(pos)
                    new = f.read()
                    pos = f.tell()
                for line in new.splitlines():
                    if line.strip():
                        self.ui.call(self.submit, line)

    def stop_hand(self):
        p = self.proc
        if not p or p.poll() is not None:
            return
        open(STOP_FILE, "w").close()
        try:
            p.wait(8)
        except subprocess.TimeoutExpired:
            p.kill()

    def win(self, app: str) -> int | None:
        h = self.target.get(app)
        if h and ctypes.windll.user32.IsWindow(h) and h in _app_windows(app):
            return h
        hs = _app_windows(app)
        return hs[0] if hs else None

    # ── 화면 ──
    def shot(self, app: str | None = None):
        if app:
            h = self.win(app)
            if h:
                try:
                    drive.front(h)
                    time.sleep(0.5)
                except Exception:
                    pass
        return ImageGrab.grab(bbox=LEFT, all_screens=True)

    # ── 계획 ──
    def plan(self, instr: str, done: list[str], note: str = "") -> list[dict]:
        text = (f"User instruction (Korean): {instr}\n"
                f"Open windows: {json.dumps(open_windows(), ensure_ascii=False)}\n"
                + (f"Steps already finished: {json.dumps(done, ensure_ascii=False)}\nPlan only the REMAINING steps.\n" if done else "")
                + (f"Problem so far: {note}\n" if note else ""))
        d = ask(self.sess, self.purl, PLAN_SYS, text, self.shot(), effort="low")
        steps = [s for s in d.get("steps", []) if isinstance(s, dict) and s.get("title")]
        cjk = re.compile(r"[\u4e00-\u9fff]+")
        for s in steps:
            for k in ("title", "goal", "check"):
                if isinstance(s.get(k), str):
                    s[k] = cjk.sub("", s[k]).strip()
            long = bool(s.get("long")) or float(s.get("seconds") or 0) >= 600
            if not (s.get("goal") or "").strip() and not s.get("type") and (long or not (s.get("launch") or "").strip()):
                s["goal"] = s["title"]  # 열기만으로 끝나지 않는 단계는 제목을 손의 목표로
        print("[계획] " + json.dumps(steps, ensure_ascii=False), flush=True)
        return steps

    def verify(self, step: dict) -> tuple[bool, str]:
        app = step.get("app") or None
        img = self.shot(app if app and _app_windows(app) else None)
        d = ask(self.sess, self.purl, VERIFY_SYS,
                f"Step: {step['title']}\nDone when: {step.get('check') or step['title']}", img, effort="low", max_tokens=2500)
        return bool(d.get("done")), str(d.get("why", ""))

    # ── 실행 ──
    def launch(self, step: dict) -> str:
        target = (step.get("launch") or "").strip()
        app = step.get("app") or ""
        if not target:
            prof = APPS.get(app)
            if prof and prof["launch"] and not _app_windows(app):
                target = prof["launch"]
        if not target:
            return ""
        if not re.match(r"^(https?|steam)://", target) and _app_windows(app) and step.get("skip_if_done", True) is not False:
            self.target.setdefault(app, _app_windows(app)[0])
            return "이미 열려 있음"
        before = set(_app_windows(app)) if app else set()
        os.startfile(target)
        for _ in range(60):
            if self.cancel.is_set():
                return "취소"
            new = [h for h in _app_windows(app)] if app else []
            fresh = [h for h in new if h not in before]
            if fresh:
                self.target[app] = fresh[0]
                break
            if new and re.match(r"^(https?|steam)://", target):  # 주소는 기존 창의 새 탭으로 열림
                break
            time.sleep(1)
        time.sleep(2)
        return f"열기: {target[:60]}"

    def run_hand(self, step: dict) -> int:
        app = step["app"]
        prof = APPS.get(app, {"flags": []})
        secs = max(60.0, min(float(step.get("seconds") or 180), 3600.0))
        goal = step["goal"]
        if prof.get("goal_hint") and secs >= 600:
            secs = min(secs, self.max_game_seconds)
            goal = goal + " " + prof["goal_hint"]
        cmd = [PY, "-u", "-W", "ignore", os.path.join(HERE, "qdive2.py"), "--app", app, "--seconds", str(int(secs))] + prof["flags"]
        if self.hurl:
            cmd += ["--hand-url", self.hurl]
        if secs < 600:
            cmd += ["--no-learn"]
        cmd.append(goal)
        if other_hand():
            self.ui.post("Q다이브", f"다른 Q다이브 손(pid {other_hand()})이 이미 조작 중이라 시작하지 않아요")
            return 1
        try:
            os.remove(STOP_FILE)
        except OSError:
            pass
        log = open(os.path.join(HERE, "agent_hand.log"), "a", encoding="utf-8")
        log.write(f"\n===== {time.strftime('%H:%M:%S')} {step['title']}\n")
        log.flush()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT, env=env)
        open(HAND_LOCK, "w").write(str(os.getpid()))
        long = bool(step.get("long")) or float(step.get("seconds") or 0) >= 600
        t_chk = time.time()
        while self.proc.poll() is None:
            if self.cancel.is_set():
                self.stop_hand()
                break
            if not long and time.time() - t_chk > 15:  # 짧은 단계: 끝났으면 손을 바로 멈추고 다음으로
                t_chk = time.time()
                try:
                    img = ImageGrab.grab(bbox=LEFT, all_screens=True)  # 손이 쓰는 창을 건드리지 않고 그대로 본다
                    d = ask(self.sess, self.purl, VERIFY_SYS,
                            f"Step: {step['title']}\nDone when: {step.get('check') or step['title']}", img, max_tokens=2500)
                    if d.get("done"):
                        log.write(f"[지휘자] 단계 확인됨 → 손 멈춤: {d.get('why')}\n")
                        log.flush()
                        self.stop_hand()
                        break
                except Exception:
                    pass
            time.sleep(0.5)
        log.close()
        try:
            os.remove(HAND_LOCK)
        except OSError:
            pass
        return self.proc.returncode or 0

    def do(self, instr: str):
        self.cancel.clear()
        self.target = {}
        if re.fullmatch(r"\s*(멈춰|그만|정지|중지|스톱|stop)\s*[.!]?\s*(해|해줘|해 줘)?\s*", instr, re.I):
            self.ui.post("Q다이브", "멈췄어요")
            self.ui.show_plan([], 0)
            self.ui.status("대기 중")
            return
        t0 = time.time()
        self.ui.status("계획 중…")
        done: list[str] = []
        try:
            steps = self.plan(instr, done)
        except Exception as e:
            self.ui.post("Q다이브", f"계획 실패: {e}")
            return
        self.ui.show_plan(steps, 0)
        self.ui.post("Q다이브", f"{len(steps)}단계로 나눴어요 ({time.time() - t0:.0f}초)")
        replans, i = 0, 0
        while i < len(steps) and not self.cancel.is_set():
            st = steps[i]
            self.ui.show_plan(steps, i, done_n=i)
            self.ui.status(f"{i + 1}/{len(steps)} {st['title']}")
            long = bool(st.get("long")) or float(st.get("seconds") or 0) >= 600
            pre = not long and not st.get("type") and st.get("skip_if_done", True) is not False
            try:
                ok, why = self.verify(st) if pre else (False, "")
            except Exception as e:
                ok, why = False, f"확인 실패 {e}"
            if ok:
                self.ui.post("Q다이브", f"✓ {st['title']} — 이미 되어 있음 ({why})")
                done.append(st["title"])
                i += 1
                continue
            msg = self.launch(st)
            if msg:
                self.ui.post("Q다이브", f"▶ {st['title']} — {msg}")
            if self.cancel.is_set():
                break
            if st.get("type") and self.win(st.get("app") or ""):
                drive.front(self.win(st["app"]))
                time.sleep(0.4)
                drive.type_text(str(st["type"]))
                self.ui.post("Q다이브", f"▶ {st['title']} — 바로 입력")
                time.sleep(0.5)
                ok, why = self.verify(st)
            elif (st.get("goal") or "").strip():
                if not _app_windows(st.get("app") or ""):
                    ok, why = False, f"'{st.get('app')}' 창을 찾지 못함"
                else:
                    self.ui.post("Q다이브", f"▶ {st['title']} — 화면 조작 시작 (최대 {int(min(float(st.get('seconds') or 180), self.max_game_seconds if long else 3600))}초)")
                    self.run_hand(st)
                    if self.cancel.is_set():
                        break
                    ok, why = self.verify(st)
            else:
                ok, why = self.verify(st)
            if ok:
                self.ui.post("Q다이브", f"✓ {st['title']} ({why})")
                done.append(st["title"])
                i += 1
                continue
            self.ui.post("Q다이브", f"✗ {st['title']} — {why}")
            if long:
                self.ui.post("Q다이브", "긴 작업이 제한 시간 안에 끝나지 않았어요. 여기서 멈춥니다 (다시 시키면 이어서 합니다)")
                break
            if replans >= 3:
                self.ui.post("Q다이브", "세 번 다시 계획해도 안 돼서 멈춥니다")
                break
            replans += 1
            self.ui.status("다시 계획 중…")
            try:
                steps = steps[:i] + self.plan(instr, done, f"step '{st['title']}' failed: {why}")
            except Exception as e:
                self.ui.post("Q다이브", f"다시 계획 실패: {e}")
                break
            self.ui.show_plan(steps, i, done_n=i)
        if not self.cancel.is_set():
            self.ui.show_plan(steps, len(steps), done_n=len(done))
            n = len(done)
            self.ui.post("Q다이브", f"끝: {n}/{len(steps)}단계 완료, {time.time() - t0:.0f}초")
            self.ui.status("대기 중")

    def worker(self):
        while True:
            instr = self.inq.get()
            while not self.inq.empty():  # 밀린 지시는 가장 새 것만
                instr = self.inq.get()
            try:
                self.do(instr)
            except Exception as e:
                self.ui.post("Q다이브", f"오류: {e}")
                self.ui.status("대기 중")


class Chat:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Q다이브 채팅")
        self.root.attributes("-topmost", True)
        self.root.geometry("440x640+4020+60")  # 오른쪽 모니터 (작업 화면을 가리지 않게)
        self.root.configure(bg="#1e1f24")
        self.stat = tk.Label(self.root, text="대기 중", fg="#9fe0a8", bg="#1e1f24", anchor="w", font=("맑은 고딕", 10, "bold"))
        self.stat.pack(fill="x", padx=8, pady=(8, 2))
        self.plan_box = tk.Text(self.root, height=9, bg="#26272e", fg="#e8e8e8", bd=0, font=("맑은 고딕", 10), wrap="word")
        self.plan_box.pack(fill="x", padx=8, pady=4)
        self.log = tk.Text(self.root, bg="#17181c", fg="#d8d8d8", bd=0, font=("맑은 고딕", 10), wrap="word")
        self.log.pack(fill="both", expand=True, padx=8, pady=4)
        self.log.tag_config("me", foreground="#8cc8ff")
        self.entry = tk.Entry(self.root, font=("맑은 고딕", 11), bg="#2c2d35", fg="white", insertbackground="white")
        self.entry.pack(fill="x", padx=8, pady=(4, 10), ipady=6)
        self.entry.bind("<Return>", self._enter)
        self.agent: Agent | None = None

    def call(self, fn, *a):
        self.root.after(0, lambda: fn(*a))

    def _enter(self, _e=None):
        t = self.entry.get()
        self.entry.delete(0, "end")
        if self.agent:
            self.agent.submit(t)

    def post(self, who: str, text: str):
        def f():
            self.log.insert("end", f"[{time.strftime('%H:%M:%S')}] {who}: {text}\n", "me" if who == "나" else ())
            self.log.see("end")
        self.call(f)
        print(f"[{who}] {text}", flush=True)

    def status(self, text: str):
        self.call(lambda: self.stat.config(text=text))

    def show_plan(self, steps: list[dict], cur: int, done_n: int = 0):
        def f():
            self.plan_box.delete("1.0", "end")
            for k, s in enumerate(steps):
                mark = "✓" if k < done_n else ("▶" if k == cur else "·")
                self.plan_box.insert("end", f"{mark} {k + 1}. {s['title']}\n")
        self.call(f)


def main() -> int:
    ui = Chat()
    ag = Agent(ui)
    ui.agent = ag
    threading.Thread(target=ag.worker, daemon=True).start()
    threading.Thread(target=ag.watch_inbox, daemon=True).start()
    if len(sys.argv) > 1:
        ui.root.after(500, lambda: ag.submit(" ".join(sys.argv[1:])))
    ui.post("Q다이브", "지시를 입력하세요 (작업 중 새 지시를 보내면 바로 바뀝니다)")
    ui.root.mainloop()
    ag.cancel.set()
    ag.stop_hand()
    return 0


if __name__ == "__main__":
    sys.exit(main())
