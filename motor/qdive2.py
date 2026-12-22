"""Q다이브 2: 두뇌(Qwen4 생각 모드)와 손(빠른 실행)을 나눈 구조.

  python qdive2.py --app "Vampire Crawlers" --zoom 0.508,0.708,0.732,0.991 "이번 판을 진행해 줘"

두뇌 스레드  : 최신 화면을 보고 생각한 뒤 '계획'(단계 목록)을 세운다. 손이 마지막 단계를 시작하면
               그 다음 계획을 미리 생각해 둔다 (손이 기다리지 않게). 손이 '막힘/큰 변화'를 알리면 바로 다시 짠다.
손 스레드    : 계획의 지금 단계 하나만 실행한다.
               - keys : 정해진 키 순서를 프로그램이 바로 누른다 (모델 없음). 이동키가 안 먹히거나 화면이 크게 바뀌면 보고.
               - act  : 짧은 하위 목표(전투 한 판, 보상 고르기)를 Qwen4 빠른 모드가 한 걸음씩 처리한다.
               - click / type / wait / open_url / open_app : 한 번 실행.
개선 자료    : traces/<시각>/ 에 화면(작게)·계획·행동·화면 변화를 JSONL 로 남긴다 → 나중에 작은 손 모델 학습/평가용.
스킬         : 100 손걸음마다, 그리고 끝날 때 스킬 파일을 갱신 (두뇌가 낸 'lesson' 포함). 멈춤: STOP 파일 / Ctrl+Shift+Q.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "D:/freefall/ptt")

import numpy as np  # noqa: E402
import requests  # noqa: E402
from PIL import Image, ImageGrab  # noqa: E402

import drive  # noqa: E402
import fast_click as fc  # noqa: E402
import minimap as mm  # noqa: E402
import hand_line as hl
import vc_guard
import vc_battle as vb  # noqa: E402
import reflect  # noqa: E402
from overlay import Overlay  # noqa: E402
from run_motor import find_window, monitor_rect, planner_url, stop_keys_down  # noqa: E402

MOVE_KEYS = {"w", "s", "up", "down"}

BATTLE_LINE = (' {"battle": true}                                     auto-play the WHOLE card battle (plays cards, ends turns)\n'
               '                                                      until the battle is over; use it whenever a card battle is on screen\n')
GOTO_LINE = (' {"goto": [x, y]}                                     WALK to that point of the ENLARGED MINIMAP image (0-1000 grid,\n'
             '                                                      x right, y down; e.g. the icon you want). A program finds the\n'
             '                                                      shortest path and turns/steps by itself; it stops on arrival,\n'
             '                                                      or when a battle/event starts. Use it for ALL dungeon walking.\n')
BRAIN_SYSTEM = """You are the planning brain of a PC-control agent. A fast hand executes your plan; you think carefully.
Each time you get: the current screenshot (and maybe an enlarged crop of an important region such as a minimap),
the user's goal, recent events from the hand, and what the hand is still executing.
Think step by step about the situation (where things are, which direction, what the next sub-goal is), then reply with ONE JSON object:
{"screen": "<FIRST name the screen type, e.g. dungeon | battle | reward | village | world_map | pause | dialog | title, from its visual cues>",
 "situation": "<short English description of the screen state, including the numbers you read (HP x/y, floor, gold) and your facing>",
 "say": "<1 short Korean sentence for the user: what you plan and why>",
 "plan": [ <2 to 6 steps, executed in order> ],
 "lesson": "<a NEW verified lesson about this app learned from the events, or empty>",
 "goal_done": false}
Step types:
 {"keys": ["q","q","w","w"], "why": "..."}          exact keys pressed in order by a program (use for movement / known key sequences)
 {"act": "<short English sub-goal>", "max_steps": 12} the fast hand looks at the screen and handles it step by step
                                                      (use for card battles, reward or menu screens, anything needing looking)
 {"click": "<English description of the element>"}  one click (only when the cursor is not locked)
 {"type": "<text>"} | {"wait": 1.5} | {"open_url": "https://..."} | {"open_app": "notepad"}
{battle_line}{goto_line}Rules: plans must start from the CURRENT screen (or from where the hand will be after the steps it is still executing, if told).
Decide the screen type before anything else; a menu or dialog drawn over another screen belongs to the screen underneath, so read what is behind it.
For grid movement, write it out: current facing -> target facing -> turn keys (as the app guide defines turn left / turn right), then the forward keys.
Never repeat keys or steps that are listed as still executing; plan only what comes after them.
Survive first: when HP is below half, choose healing, '?' events and chests before bosses or risky fights, and in a battle use defence/heal cards before ending the turn.
After a failed step, do not re-send the same broad "act": look again and write the exact keys.
Keep key sequences short (max ~6 keys) so mistakes are caught early.
In a grid dungeon NEVER use "act" for walking: write the exact keys yourself (you will be asked again right after they run).
If the app's keys are known (e.g. card battle: move highlight, play, end turn), plan those exact keys too, counting from what is selected now;
you will see the result and plan again. Use "act" only when you truly cannot tell which keys are needed. Plan only up to the next decision point. Set goal_done true only if the screen proves the goal is reached."""

HAND_SUBGOAL = ("\nYou are the fast hand. Do ONLY this sub-goal from the planner, then reply done: {sub}\n"
                "Reply done as soon as the sub-goal is finished or clearly impossible (say why in 'say').")


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.plan: list[dict] = []
        self.idx = 0
        self.ver = 0
        self.events: list[str] = []
        self.need_plan = threading.Event()
        self.need_plan.set()
        self.running = True
        self.goal_done = False
        self.say = ""
        self.epoch = 0  # 손이 실패해 계획을 버릴 때마다 +1 → 그 전에 생각하던 계획은 버린다

    def event(self, text: str, replan: bool = False):
        with self.lock:
            self.events.append(text)
            self.events = self.events[-30:]
        if replan:
            with self.lock:
                self.plan, self.idx = [], 0  # 지금 계획은 버리고 새로
                self.epoch += 1
            self.need_plan.set()


class Trace:
    """개선용 기록: 화면(640x360 JPEG) + JSONL 한 줄씩."""

    def __init__(self, root: str):
        self.dir = os.path.join(root, time.strftime("%Y%m%d_%H%M%S"))
        os.makedirs(self.dir, exist_ok=True)
        self.f = open(os.path.join(self.dir, "trace.jsonl"), "a", encoding="utf-8")
        self.n = 0
        self.lock = threading.Lock()

    def add(self, kind: str, img: Image.Image | None = None, **kw):
        with self.lock:
            self.n += 1
            rec = {"t": round(time.time(), 2), "n": self.n, "kind": kind, **kw}
            if img is not None:
                name = f"{self.n:05d}_{kind}.jpg"
                img.convert("RGB").resize((640, 360)).save(os.path.join(self.dir, name), "JPEG", quality=70)
                rec["img"] = name
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.f.flush()


def b64(img: Image.Image, size) -> str:
    import base64
    b = io.BytesIO()
    img.convert("RGB").resize(size, Image.BILINEAR).save(b, "JPEG", quality=85)
    return base64.b64encode(b.getvalue()).decode()


def ask_brain(sess, url, model, system, goal, shot, zoom, events, executing, effort):
    # 고정 글(목표)을 이미지보다 앞에: 서버가 시스템+목표까지는 캐시를 재사용 (매번 3.5k 토큰 재계산 방지)
    content = [{"type": "text", "text": f"User goal (Korean): {goal}\n"
                + ("Second image: enlarged crop of the important region (e.g. the minimap).\n" if zoom else "")},
               {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64(shot, (1280, 720))}}]
    if zoom:
        W, H = shot.size
        crop = shot.crop((int(zoom[0] * W), int(zoom[1] * H), int(zoom[2] * W), int(zoom[3] * H)))
        k = min(3.0, 640 / max(1, crop.width))  # 확대 이미지는 폭 640 이하로: 이미지 토큰이 입력 대부분이라
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,"
                                                           + b64(crop, (int(crop.width * k), int(crop.height * k)))}})
    text = ("Recent events from the hand (oldest first):\n" + ("\n".join(events[-15:]) or "(none)") + "\n"
            + (f"The hand is STILL EXECUTING these steps; plan what comes AFTER them: {json.dumps(executing, ensure_ascii=False)}\n"
               if executing else "The hand is idle and waiting for your plan.\n"))
    content.append({"type": "text", "text": text})
    body = {"model": model, "temperature": 0.2, "max_tokens": 6000, "cache_prompt": True, "id_slot": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    # Muse 템플릿: enable_thinking:false 는 무시되고, reasoning_effort 가 없으면 xhigh(512) 로 감 → 항상 low/medium/high/xhigh 중 하나를 보냄
    body["reasoning_effort"] = effort if effort in ("low", "medium", "high", "xhigh") else "low"
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=180)
    r.raise_for_status()
    rj = r.json()
    msg = rj["choices"][0]["message"]
    out = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    i = out.find("{")
    if i < 0:  # 서버가 답 JSON을 생각 칸에 넣어 보낼 때가 있음
        j = reasoning.rfind('{"situation"')
        if j < 0:
            raise ValueError(f"no JSON: {out[:200]}")
        out, i = reasoning, j
    d = json.JSONDecoder().raw_decode(out[i:])[0]
    d["_reasoning_chars"] = len(reasoning)
    d["_completion_tokens"] = (rj.get("usage") or {}).get("completion_tokens")
    d["_prompt_tokens"] = (rj.get("usage") or {}).get("prompt_tokens")
    return d


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("goal")
    ap.add_argument("--app", required=True)
    ap.add_argument("--model", default="qwen4-35b-a3b-balanced")
    ap.add_argument("--effort", default="low", help="두뇌 생각 깊이: low / high / xhigh")
    ap.add_argument("--zoom", default="", help="두뇌에게 확대해서 따로 보여줄 영역 (화면 비율 x0,y0,x1,y1)")
    ap.add_argument("--seconds", type=float, default=900)
    ap.add_argument("--no-learn", action="store_true")
    ap.add_argument("--hand-url", default="", help="작은 손 모델 주소 (예: http://host:8450/v1). 비우면 두뇌 모델이 손도 맡음")
    ap.add_argument("--hand-model", default="hand")
    ap.add_argument("--combo", action="store_true", help="Vampire Crawlers: 두뇌가 턴마다 손패 비용을 읽고 싼 카드부터 내서 콤보")
    ap.add_argument("--vc-guard", action="store_true", help="Vampire Crawlers: 일시정지/마을로 나가기 확인창을 자동으로 닫아 판 포기 방지")
    ap.add_argument("--keys-only", action="store_true", help="이 앱은 키로만 조작 (보상 화면에서 커서가 풀려도 클릭 안 함)")
    ap.add_argument("--goto", action="store_true", help="미니맵(--zoom 영역)을 코드로 읽어 길찾기 걷기 단계 사용")
    ap.add_argument("--battle-probe", default="0.81,0.815,0.87,0.86", help="전투 중에만 베이지색인 버튼 자리 (화면 비율)")
    ap.add_argument("--battle-keys", default="", help="자동 전투 키 '내기,다음카드,턴종료' (예: enter,d,space). 비우면 자동 전투 없음")
    args = ap.parse_args()
    zoom = [float(v) for v in args.zoom.split(",")] if args.zoom else None

    purl = planner_url()
    gurl = fc.GROUND_URL or re.sub(r":\d+/v1/?$", ":8446/v1", purl.rstrip("/")) + "/chat/completions"
    hwnd = find_window(args.app)
    rect = monitor_rect(hwnd)
    L, T, R, B = rect
    app_pid = fc.pid_of(hwnd)
    guide, skill = fc.load_guide(args.app), fc.load_skill(args.app)
    probe = [float(v) for v in args.battle_probe.split(",")]
    bkeys = [k.strip() for k in args.battle_keys.split(",") if k.strip()]
    brain_sys = BRAIN_SYSTEM.replace("{battle_line}", BATTLE_LINE if len(bkeys) == 3 else "") \
        .replace("{goto_line}", GOTO_LINE if args.goto else "") + ("\n\nApp guide (authoritative):\n" + guide if guide else "") \
        + ("\n\nSkill file (lessons so far):\n" + skill if skill else "")
    base_sys = brain_sys
    strat = reflect.load_strategy(args.app)
    sysbox = [base_sys + ("\n\nStrategy lessons from past runs (follow them when choosing routes, rewards, fights):\n" + strat if strat else "")]
    hist: list[str] = []  # 두뇌가 본 상황들 (죽은 뒤 돌아보기용)
    reflected = {"t": 0.0}
    hand_sys = fc.build_system(guide, skill)
    hurl = args.hand_url or purl
    hmodel = args.hand_model if args.hand_url else args.model
    hand_line_sys = hl.build_hand_system(guide, skill)
    st = State()
    stop = threading.Event()
    ov = Overlay(on_stop=stop.set)
    ov.user(args.goal)
    tr = Trace(os.path.join(os.path.dirname(os.path.abspath(__file__)), "traces"))
    tr.add("start", goal=args.goal, app=args.app, effort=args.effort, zoom=zoom)
    with open(os.path.join(tr.dir, "hand_system.txt"), "w", encoding="utf-8") as f:  # 손 학습 데이터용: 실제로 보낸 시스템 문구
        f.write(hand_line_sys)
    with open(os.path.join(tr.dir, "brain_system.txt"), "w", encoding="utf-8") as f:  # 두뇌 평가·학습용: 시작 때 두뇌 시스템 문구
        f.write(sysbox[0])
    log: list[str] = []  # 스킬 학습용 요약 기록
    lessons: list[str] = []
    learned = {"skill": skill, "at": 0}
    hand_steps = [0]
    t_start = time.time()
    print(f"[시작] 두뇌 생각={args.effort}, 확대영역={zoom}, 기록={tr.dir}")

    def grab() -> Image.Image:
        return ImageGrab.grab(bbox=rect, all_screens=True)

    def front():
        fc.unstick()
        if fc.pid_of(fc.user32.GetForegroundWindow()) != app_pid:
            drive.front(hwnd)
            time.sleep(0.3)

    # ───────────── 두뇌 ─────────────
    def brain_loop():
        sess = requests.Session()
        while st.running and not stop.is_set():
            if not st.need_plan.wait(0.2):
                continue
            st.need_plan.clear()
            with st.lock:
                executing = st.plan[st.idx:] if st.plan else []
                events = list(st.events)
                epoch = st.epoch
            shot = grab()
            t0 = time.perf_counter()
            ov.state("thinking", "두뇌 생각 중")
            try:
                d = ask_brain(sess, purl, args.model, sysbox[0], args.goal, shot, zoom, events, executing, args.effort)
            except Exception as e:  # noqa: BLE001
                print(f"[두뇌] 오류: {e}")
                time.sleep(1)
                st.need_plan.set()
                continue
            ms = (time.perf_counter() - t0) * 1000
            plan = [s for s in (d.get("plan") or []) if isinstance(s, dict)][:6]
            say = d.get("say") or ""
            print(f"[두뇌 {ms/1000:.1f}s 생각{d.get('_reasoning_chars', 0)}자 입력{d.get('_prompt_tokens')}토큰] {d.get('situation', '')} | {say}\n        계획: {json.dumps(plan, ensure_ascii=False)}")
            tr.add("brain", shot, ms=round(ms), reasoning_chars=d.get("_reasoning_chars"),
                   completion_tokens=d.get("_completion_tokens"), prompt_tokens=d.get("_prompt_tokens"), situation=d.get("situation"), say=say, plan=plan,
                   lesson=d.get("lesson"), executing=executing, events=events[-15:])
            if say:
                ov.bot(say)
            sit = str(d.get("situation") or "")
            hist.append(f"[{int(time.time()-t_start)}s] " + sit[:220])
            if ("GAME OVER" in sit.upper() or "체력이 0" in sit) and time.time() - reflected["t"] > 300 and not args.no_learn:
                reflected["t"] = time.time()
                threading.Thread(target=do_reflect, args=(list(hist), "died"), daemon=True).start()
                hist.clear()
            if d.get("lesson"):
                lessons.append(str(d["lesson"]))
                log.append("BRAIN LESSON: " + str(d["lesson"]))
            with st.lock:
                if st.epoch != epoch:  # 생각하는 사이 손이 실패를 알림: 낡은 계획이라 버리고 다시
                    print("[두뇌] 생각하는 사이 상황이 바뀌어 이 계획은 버림")
                    st.need_plan.set()
                    continue
                if d.get("goal_done"):
                    st.goal_done = True
                if executing and st.plan:  # 손이 아직 하던 중: 뒤에 이어 붙인다
                    st.plan = st.plan[: st.idx] + executing + plan
                else:
                    st.plan, st.idx = plan, 0
                st.ver += 1

    # ───────────── 손 ─────────────
    def safe_key(k: str, hold: float = 0.1) -> bool:
        """키 하나 누르기. --vc-guard면 일시정지 메뉴·'마을로 나가기' 확인창에서 판을 버리지 않게 막는다."""
        if args.vc_guard:
            found = vc_guard.back_out(fc.hold_key)
            if found:
                print(f"   [지킴이] {found} 화면 -> 판 유지하고 던전으로 복귀 (키 {k} 취소)")
                tr.add("guard", None, found=found, key=k)
                log.append(f"GUARD: {found} was open; closed it and returned to the run. Never open the pause menu.")
                return True
        ok = fc.hold_key(k, hold)
        if args.vc_guard and k == "esc":
            time.sleep(0.9)
            found = vc_guard.back_out(fc.hold_key)
            if found:
                print(f"   [지킴이] esc 가 {found} 을 열어 닫음")
                tr.add("guard", None, found=found, key=k)
                log.append("GUARD: esc opened the pause menu; closed it. Do not press esc in the dungeon.")
        return ok

    def press_keys(keys: list[str]) -> tuple[bool, str]:
        prev = grab()
        for k in keys:
            k = str(k).lower().strip()
            front()
            ok = safe_key(k, 0.1)
            time.sleep(0.35)
            cur = grab()
            ch = fc.changed(prev, cur)
            hand_steps[0] += 1
            tr.add("hand_key", cur, key=k, change=round(ch, 3), ok=ok)
            log.append(f"key {k} -> screen changed {ch:.0%}" + (" (NOTHING happened)" if ch < 0.01 else ""))
            if not ok:
                return False, f"unknown key {k}"
            if k in MOVE_KEYS and ch < 0.01:
                return False, f"key {k} did nothing (blocked by a wall?)"
            if ch > 0.45 and k in MOVE_KEYS:
                return False, f"key {k} changed the screen a lot ({ch:.0%}): something new happened (battle/event?)"
            prev = cur
        return True, "ok"

    def run_act(sub: str, max_steps: int) -> tuple[bool, str]:
        sess = requests.Session()
        hist: list[str] = []
        prev = None
        for i in range(max_steps):
            if stop.is_set() or not st.running:
                return False, "stopped"
            front()
            shot = grab()
            if prev is not None and hist:
                ch = fc.changed(prev, shot)
                hist[-1] += f" -> screen changed {ch:.0%}" + (" (NOTHING happened)" if ch < 0.01 else "")
                log.append(hist[-1])
            locked = args.keys_only or fc.cursor_locked()
            try:
                t_h = time.time()
                if args.hand_url:  # 작은 손: 한 줄 답, 0.3초
                    d = hl.ask_hand(sess, hurl, hmodel, hand_line_sys, args.goal, sub, fc.jpeg_b64(shot), hist,
                                    keys_only=locked)
                else:
                    d = fc.ask_planner(sess, hurl, hmodel, args.goal + HAND_SUBGOAL.format(sub=sub),
                                       fc.jpeg_b64(shot), hist, keys_only=locked, system=hand_sys)
                d["_ms"] = int((time.time() - t_h) * 1000)
            except Exception as e:  # noqa: BLE001
                hist.append(f"error {e}")
                continue
            act = (d.get("action") or "").lower()
            hand_steps[0] += 1
            tr.add("hand_act", shot, sub=sub, action=d, locked=locked, hist=hist[-6:], keys_only=locked)
            if d.get("say"):
                ov.bot(d["say"])
            print(f"   손[{sub[:30]}] {act} {d.get('key') or d.get('target') or d.get('text') or ''} | {d.get('say', '')}")
            if act == "done":
                return True, d.get("say") or "done"
            if act == "key":
                safe_key(d.get("key") or "")
                hist.append(f"key {d.get('key')}")
            elif act in ("click", "double_click", "right_click"):
                if locked:
                    hist.append(f"{act} -> impossible, cursor locked; use keys")
                    continue
                p = d.get("xy") or fc.locate(sess, gurl, fc.jpeg_b64(shot), d.get("target") or "")
                if not p:
                    hist.append(f"{act} '{d.get('target')}' -> could not locate")
                    continue
                x, y = L + p[0] * (R - L) // 1000, T + p[1] * (B - T) // 1000
                drive.glide(x, y)
                drive._send(drive._mouse(0x2))
                time.sleep(0.06)
                drive._send(drive._mouse(0x4))
                hist.append(f"{act} '{d.get('target')}'")
            elif act == "drag" and not locked and d.get("xy2"):
                (x1, y1), (x2, y2) = d["xy"], d["xy2"]
                drive.drag(L + x1 * (R - L) // 1000, T + y1 * (B - T) // 1000,
                           L + x2 * (R - L) // 1000, T + y2 * (B - T) // 1000)
                hist.append(f"drag {x1},{y1} -> {x2},{y2}")
            elif act == "type":
                drive.type_text(d.get("text") or "")
                hist.append(f"type {d.get('text')!r}")
            else:
                time.sleep(min(3.0, max(0.3, float(d.get("seconds") or 1))))
                hist.append("wait")
            prev = shot
            time.sleep(0.2)
        return False, f"sub-goal not finished in {max_steps} steps"

    def is_battle(sess, shot) -> str:
        """전투 화면인지 색으로 본다(0초): '턴 종료' 버튼 자리(--battle-probe)가 베이지색이면 전투.
        (4B에게 물어보니 던전 화면도 전투라고 자주 틀려서 바꿈.)"""
        w, h = shot.size
        x0, y0, x1, y1 = probe
        a = np.asarray(shot.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h))).convert("RGB")).astype(int)
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        frac = float(((r > 150) & (g > 120) & (b < 150) & (r > b + 40)).mean())
        if frac > 0.3:
            return "BATTLE"
        # '턴 종료' 자리가 Windows 알림 등에 가려질 때: 왼쪽 '모두 재생' 베이지 버튼으로도 본다
        a2 = np.asarray(shot.crop((int(0.125 * w), int(0.815 * h), int(0.195 * w), int(0.865 * h))).convert("RGB")).astype(int)
        r2, g2, b2 = a2[..., 0], a2[..., 1], a2[..., 2]
        frac2 = float(((r2 > 150) & (g2 > 120) & (b2 < 150) & (r2 > b2 + 40)).mean())
        return "BATTLE" if frac2 > 0.3 else "OTHER"

    def reward_open(shot) -> bool:
        """레벨 업/보상 패널(남색 판)이 떠 있나."""
        im = shot if shot.size == (1920, 1080) else shot.resize((1920, 1080))
        a = np.asarray(im.crop((430, 300, 560, 330)).convert("RGB")).astype(int)
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        return float(((abs(r - 75) < 25) & (abs(g - 82) < 25) & (abs(b - 125) < 30)).mean()) > 0.6

    def run_battle_combo(max_s: float = 240) -> tuple[bool, str]:
        """턴마다 두뇌가 손패(비용·선택된 카드)를 한 번 읽고, 코드가 싼 카드부터 정확한 a/d 로 내서 콤보를 쌓는다."""
        sess = requests.Session()
        t0, played, turns, last_left = time.time(), 0, 0, None
        ov.bot("콤보 전투: 손패를 읽고 싼 카드부터 냅니다")
        hand_box = vb.HAND_BOX
        box = {}

        def press(k):
            if k == "enter":
                box["before"] = grab()
            fc.hold_key(k, 0.08)
            time.sleep(0.18)

        def ok() -> bool:
            time.sleep(0.7)
            after = grab()
            b0 = box["before"].resize((1920, 1080)).crop(hand_box)
            ch = fc.changed(b0, after.resize((1920, 1080)).crop(hand_box))
            tr.add("battle_key", None, ch=round(ch, 3))
            return ch > 0.08

        while time.time() - t0 < max_s:
            if stop.is_set() or not st.running:
                return False, "stopped"
            front()
            shot = grab()
            if reward_open(shot):
                tr.add("battle_end", shot, played=played, turns=turns, screen="REWARD")
                return True, f"reward/level-up screen is open (after {played} cards): choose a reward"
            if is_battle(sess, shot) != "BATTLE":
                time.sleep(0.8)
                shot = grab()
                if is_battle(sess, shot) != "BATTLE":
                    tr.add("battle_end", shot, played=played, turns=turns, screen="OTHER")
                    return True, f"battle over after {played} cards, {turns} turns"
            try:
                hand = vb.read_hand(sess, purl, args.model, shot)
            except Exception as e:  # noqa: BLE001
                print(f"   [전투] 손패 읽기 실패 {e}")
                time.sleep(0.8)
                continue
            if not hand["costs"]:
                time.sleep(0.8)
                continue
            if last_left is not None and hand["costs"] == last_left:
                safe_key("space")  # 남은 카드는 못 냄 -> 턴 종료
                turns += 1
                last_left = None
                time.sleep(2.5)
                continue
            print(f"   [전투] 손패 비용 {hand['costs']} 선택 {hand['raised']}")
            tr.add("battle_hand", shot, hand=hand)
            n, left = vb.play_turn(hand, press, ok, log=print)
            played += n
            last_left = left or None
            if n == 0:
                safe_key("space")
                turns += 1
                last_left = None
            time.sleep(1.8)
        return False, f"battle still going after {max_s:.0f}s ({played} cards, {turns} turns)"

    def run_battle(max_s: float = 150) -> tuple[bool, str]:
        """카드 전투 전체를 프로그램이 친다: 내기 키 -> 화면이 안 바뀌면(마나 부족) 다음 카드 -> 한 바퀴 돌면 턴 종료.
        모델은 '아직 전투 중인가'만 본다. 모델 호출이 적어 빠르고, 12걸음 제한에 걸려 실패하지 않는다."""
        play, nxt, end = bkeys
        sess = requests.Session()
        t0, misses, played, turns = time.time(), 0, 0, 0
        ov.bot("자동 전투: 카드를 내고, 낼 게 없으면 턴을 넘깁니다")
        while time.time() - t0 < max_s:
            if stop.is_set() or not st.running:
                return False, "stopped"
            front()
            shot = grab()
            kind = is_battle(sess, shot)
            if kind != "BATTLE":
                time.sleep(0.8)  # 연출 중일 수 있으니 한 번 더 본다
                shot = grab()
                kind = is_battle(sess, shot)
                if kind != "BATTLE":
                    tr.add("battle_end", shot, played=played, turns=turns, screen=kind)
                    return True, f"battle over ({kind}) after {played} cards, {turns} turns"
            fc.hold_key(play)
            time.sleep(0.7)
            after = grab()
            w_, h_ = shot.size
            hand_box = (int(0.15 * w_), int(0.62 * h_), int(0.72 * w_), h_)  # 손패 자리만 본다 (적은 늘 움직여서)
            ch = fc.changed(shot.crop(hand_box), after.crop(hand_box))
            tr.add("battle_key", None, ch=round(ch, 3), misses=misses, played=played)
            if ch > 0.08:
                played += 1
                misses = 0
                continue
            misses += 1
            if misses >= 5:  # 손패를 한 바퀴 돌았는데 낼 카드가 없음
                fc.hold_key(end)
                turns += 1
                misses = 0
                tr.add("battle_turn", shot, played=played, turns=turns)
                time.sleep(2.5)  # 적 차례 연출
            else:
                fc.hold_key(nxt)
                time.sleep(0.25)
        return False, f"battle still going after {max_s:.0f}s ({played} cards, {turns} turns)"

    failed_goto: list[tuple[float, float, float]] = []  # 닿을 수 없던 미니맵 목표 (같은 곳 되풀이 막기)

    def run_goto(tx: float, ty: float, max_steps: int = 40) -> tuple[bool, str]:
        """두뇌가 고른 미니맵 지점까지 코드가 걷는다 (미니맵 읽기 + 가장 짧은 길, 모델 호출 없음)."""
        zx0, zy0, zx1, zy1 = zoom
        box = (int(L + zx0 * (R - L)), int(T + zy0 * (B - T)), int(L + zx1 * (R - L)), int(T + zy1 * (B - T)))
        pw, ph = box[2] - box[0], box[3] - box[1]
        px, py = int(min(max(tx, 0), 1000) * pw / 1000), int(min(max(ty, 0), 1000) * ph / 1000)

        def mmimg():
            return np.asarray(ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")).astype(int)
        blocked: set[str] = set()
        for i in range(max_steps):
            if stop.is_set() or not st.running:
                return False, "stopped"
            front()
            if probe and is_battle(None, grab()) == "BATTLE":
                return True, "a battle started on the way"
            a = mmimg()
            mv = mm.next_move(a, px, py, blocked)
            if mv.get("arrived"):
                return True, f"arrived after {i} steps"
            if mv.get("error"):
                if mm.arrow(a) is None:
                    return True, "minimap hidden: an event/battle/reward screen is open"
                return False, f"goto: {mv['error']}"
            ar = mm.arrow(a)
            for k in mv["keys"]:
                fc.hold_key(k)
                time.sleep(0.3)
            time.sleep(0.35)
            b = mmimg()
            br = mm.arrow(b)
            if br is None:
                return True, "minimap hidden after a step: an event/battle/reward screen is open"
            moved = abs(br[0] - ar[0]) + abs(br[1] - ar[1])
            tr.add("goto_step", None, dir=mv["dir"], keys=mv["keys"], moved=round(moved, 1), dist=round(mv["dist_tiles"], 2))
            blocked = {mv["dir"]} if moved < 10 else set()
        return False, f"goto: not arrived in {max_steps} steps"

    def hand_loop():
        while st.running and not stop.is_set():
            with st.lock:
                step = st.plan[st.idx] if st.idx < len(st.plan) else None
                last = st.idx >= len(st.plan) - 1
                ver = st.ver
            if step is None:
                st.need_plan.set()
                time.sleep(0.1)
                continue
            if last and ("act" in step or "battle" in step or "goto" in step):  # 오래 걸리는 단계를 시작할 때만 다음 계획을 미리 생각
                st.need_plan.set()          # (키 이동은 결과를 보고 짜야 정확해서 미리 안 짬)
            ov.state("working", "손 실행 중")
            t0 = time.perf_counter()
            ok, why = True, "ok"
            try:
                if "keys" in step:
                    ok, why = press_keys([str(k) for k in step.get("keys") or []])
                elif "goto" in step and args.goto and zoom:
                    g = step["goto"]
                    gx, gy = float(g[0]), float(g[1])
                    bad = [f for f in failed_goto if abs(f[0] - gx) < 60 and abs(f[1] - gy) < 60 and time.time() - f[2] < 240]
                    if len(bad) >= 2:
                        ok, why = False, (f"goto {int(gx)},{int(gy)} SKIPPED: this spot already failed {len(bad)} times - "
                                          "it is unreachable. Pick a different target (the exit or another tile), do not retry it")
                    else:
                        ok, why = run_goto(gx, gy)
                        if not ok and "reachable" in why:
                            failed_goto.append((gx, gy, time.time()))
                elif "battle" in step and args.combo:
                    ok, why = run_battle_combo()
                elif "battle" in step and len(bkeys) == 3:
                    ok, why = run_battle()
                elif "act" in step:
                    ok, why = run_act(str(step["act"]), int(step.get("max_steps") or 12))
                elif "click" in step:
                    ok, why = run_act("click " + str(step["click"]), 2)
                elif "type" in step:
                    front()
                    drive.type_text(str(step["type"]))
                elif "wait" in step:
                    time.sleep(min(5.0, float(step["wait"] or 1)))
                elif "open_url" in step or "open_app" in step:
                    try:
                        os.startfile(str(step.get("open_url") or step.get("open_app")))
                        time.sleep(1.2)
                    except OSError as e:
                        ok, why = False, f"open failed {e}"
            except Exception as e:  # noqa: BLE001  손 스레드가 죽으면 판 전체가 멈춘다 -> 실패로 보고하고 다시 계획
                ok, why = False, f"error {type(e).__name__}: {e}"
            desc = json.dumps(step, ensure_ascii=False)[:160]
            ms = (time.perf_counter() - t0) * 1000
            print(f"[손 {ms/1000:.1f}s] {'OK ' if ok else 'FAIL'} {desc} -> {why}")
            tr.add("step_done", ok=ok, why=why, step=step, ms=round(ms))
            st.event(f"{'done' if ok else 'FAILED'}: {desc} -> {why}", replan=not ok)
            with st.lock:
                if ok and st.ver >= ver and st.idx < len(st.plan) and st.plan[st.idx] is step:
                    st.idx += 1
            # 스킬 중간 저장
            if not args.no_learn and hand_steps[0] - learned["at"] >= 100 and len(log) >= 20:
                learned["at"] = hand_steps[0]
                snap = list(log)
                threading.Thread(target=learn, args=(snap,), daemon=True).start()

    def do_reflect(h, outcome):
        try:
            p = reflect.reflect(requests.Session(), purl, args.model, args.app, args.goal, h, outcome)
            if p:
                sysbox[0] = base_sys + "\n\nStrategy lessons from past runs (follow them when choosing routes, rewards, fights):\n" + reflect.load_strategy(args.app)
            print(f"[전략] 돌아보기 저장: {p}")
        except Exception as e:  # noqa: BLE001
            print(f"[전략] 실패: {e}")

    def learn(snap):
        try:
            p = fc.learn_skill(requests.Session(), purl, args.model, args.app, learned["skill"], [args.goal], snap)
            if p:
                learned["skill"] = fc.load_skill(args.app)
            print(f"[스킬] 저장: {p}")
        except Exception as e:  # noqa: BLE001
            print(f"[스킬] 실패: {e}")

    tb = threading.Thread(target=brain_loop, daemon=True)
    th = threading.Thread(target=hand_loop, daemon=True)
    tb.start()
    th.start()
    try:
        while time.time() - t_start < args.seconds and not st.goal_done:
            if stop.is_set() or stop_keys_down() or os.path.exists(fc.STOP_FILE):
                print("[멈춤 신호]")
                break
            time.sleep(0.2)
    finally:
        st.running = False
        try:
            os.remove(fc.STOP_FILE)
        except OSError:
            pass
        time.sleep(1.0)
        el = time.time() - t_start
        print(f"끝: {el:.0f}초, 손걸음 {hand_steps[0]}, 기록 {tr.dir}")
        tr.add("end", seconds=round(el), hand_steps=hand_steps[0], lessons=lessons)
        if not args.no_learn and len(log) >= 5:
            learn(list(log))
        if not args.no_learn and len(hist) >= 20:
            do_reflect(list(hist), "time ran out before the goal")
        ov.state("done", "끝")
        time.sleep(1.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
