"""Q다이브 3: 손은 절대 기다리지 않는다.

  python qdive3.py --app "Vampire Crawlers" --zoom 0.508,0.708,0.732,0.991 --keys-only --hand-url URL "목표"

손 스레드   : 쉬지 않고 돈다. 매 걸음 최신 화면 + 지금 하위 목표 + 최근 행동 -> 작은 손 모델(4B)이 한 줄 행동(~0.2초) -> 바로 실행.
              두뇌를 기다리지 않는다. 하위 목표가 없거나 끝나면 '전체 목표 쪽으로 계속'을 하위 목표로 쓴다.
문지기      : ~1초마다 4B 에게 '지금 하위 목표가 이 화면에 아직 맞나?' 를 한 줄로 묻는다 (keep / brain: 이유).
              손의 done, 연속 무반응, 30초 경과도 두뇌를 부른다. (게임별 코드 없음)
두뇌 스레드 : 하나의 긴 대화. 시스템 문구(고정) 뒤에 사건이 생길 때마다 사용자 차례를 덧붙이고, 답도 대화에 남긴다.
              cache_prompt + id_slot 0 이라 새 차례만 다시 계산. ~20k 토큰이 넘으면 오래된 차례를 잘라낸다.
              답은 짧은 줄: goal: / then: / say: . stream 으로 받아 goal: 줄이 오는 즉시 손에게 넘긴다.
기록        : traces/<시각>/trace.jsonl  (hand / gate / brain_call / goal 기록 -> 손 쉬는 비율, 사건->목표 지연 등 측정)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "D:/freefall/ptt")

import requests  # noqa: E402
from PIL import Image, ImageGrab  # noqa: E402

import drive  # noqa: E402
import fast_click as fc  # noqa: E402
import hand_line as hl  # noqa: E402
import ptt  # noqa: E402
import reflect  # noqa: E402
import voice  # noqa: E402
from overlay import Overlay  # noqa: E402
from qdive2 import Trace, b64  # noqa: E402
from run_motor import find_window, monitor_rect, planner_url, stop_keys_down  # noqa: E402

BRAIN3_SYSTEM = """You are the planning brain of a PC-control agent. A fast hand acts on the screen several times per second,
following ONE short sub-goal from you. It never waits for you: while you think it keeps working on the last sub-goal.
This is one long conversation. Each new user turn tells you why you are called (an event), the current sub-goal,
what the hand did recently (with how much the screen changed), and usually a fresh screenshot
(and an enlarged crop of an important region such as a minimap).
Reply with short lines only, in this order, no JSON, no essay:
goal: <the ONE next sub-goal for the hand, concrete and checkable on screen; include exact keys when you know them>
then: <optional: the sub-goal after that, used when the hand finishes the first>
say: <optional: one short Korean sentence for the user>
state: <one short line of the key numbers you read on screen, e.g. stage/floor, HP x/y, money; or the screen type>
Write goal: first. Decide the screen type before choosing the sub-goal; a menu drawn over another screen belongs to the screen underneath.
For grid movement write facing -> target facing -> turn keys -> forward keys inside the goal.
Survive first: when HP is below half prefer healing, events and chests over bosses and risky fights.
If the hand reports that a sub-goal did not fit or nothing happened, give a different, more exact sub-goal; do not repeat it.
When the event says USER SAID, the user just spoke: that is now the overall goal. The hand already started on their raw words;
reply goal: with the best first sub-goal for it, and always add say: with a short spoken Korean acknowledgement."""

GATE_SYSTEM = """You watch a fast hand that is following a sub-goal on a computer screen.
Answer with exactly one line:
keep              - the hand can continue this sub-goal on this screen
brain: <few words> - the sub-goal is finished or impossible, or the screen shows something new that needs a new plan
                    (a new screen, menu, dialog, battle start/end, reward, game over, level/floor change).
Examples: "brain: battle ended", "brain: menu opened", "brain: sub-goal done"."""
GATE_REGEX = r"(keep|brain: [^\n]{1,60})"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("goal")
    ap.add_argument("--app", required=True)
    ap.add_argument("--model", default="muse")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--zoom", default="")
    ap.add_argument("--seconds", type=float, default=900)
    ap.add_argument("--no-learn", action="store_true")
    ap.add_argument("--hand-url", required=True)
    ap.add_argument("--hand-model", default="hand")
    ap.add_argument("--gate-model", default="hand-base")
    ap.add_argument("--keys-only", action="store_true")
    ap.add_argument("--refresh", type=float, default=30, help="이 초가 지나면 사건이 없어도 두뇌를 부름")
    ap.add_argument("--max-ctx", type=int, default=11000, help="두뇌 대화가 이 토큰을 넘으면 오래된 차례를 자름")
    ap.add_argument("--voice", action="store_true", help="마이크로 말하면 손이 바로 그 말로 움직이고, 두뇌가 이어서 다듬음")
    args, _unknown = ap.parse_known_args()
    zoom = [float(v) for v in args.zoom.split(",")] if args.zoom else None
    effort = args.effort if args.effort in ("low", "medium", "high", "xhigh") else "low"

    purl = planner_url()
    hwnd = find_window(args.app)
    rect = monitor_rect(hwnd)
    L, T, R, B = rect
    app_pid = fc.pid_of(hwnd)
    guide, skill = fc.load_guide(args.app), fc.load_skill(args.app)
    strat = reflect.load_strategy(args.app)
    brain_sys = (BRAIN3_SYSTEM + ("\n\nApp guide (authoritative):\n" + guide if guide else "")
                 + ("\n\nSkill file (lessons so far):\n" + skill if skill else "")
                 + ("\n\nStrategy lessons from past runs:\n" + strat if strat else ""))
    hand_sys = hl.build_hand_system(guide, skill)

    stop = threading.Event()
    lock = threading.Lock()
    S = {"goal": "", "then": "", "ver": 0, "goal_t": 0.0, "shot": None, "shot_t": 0.0,
         "brain_busy": False, "pending": [], "last_brain": 0.0, "no_effect": 0, "hand_steps": 0,
         "idle_s": 0.0, "fallback_s": 0.0, "overall": args.goal, "hold": False, "abort": False, "utter": None}
    wake = threading.Event()
    ov = Overlay(on_stop=stop.set)
    ov.user(args.goal)
    tr = Trace(os.path.join(os.path.dirname(os.path.abspath(__file__)), "traces"))
    tr.add("start", goal=args.goal, app=args.app, effort=effort, zoom=zoom, mode="qdive3",
           hand_model=args.hand_model, gate_model=args.gate_model)
    for name, txt in (("hand_system.txt", hand_sys), ("brain_system.txt", brain_sys), ("gate_system.txt", GATE_SYSTEM)):
        with open(os.path.join(tr.dir, name), "w", encoding="utf-8") as f:
            f.write(txt)
    log: list[str] = []
    hist: list[str] = []
    t_start = time.time()
    print(f"[시작 qdive3] 손={args.hand_model} 문지기={args.gate_model} 두뇌 생각={effort} 기록={tr.dir}")

    def grab() -> Image.Image:
        return ImageGrab.grab(bbox=rect, all_screens=True)

    def front():
        fc.unstick()
        if fc.pid_of(fc.user32.GetForegroundWindow()) != app_pid:
            drive.front(hwnd)
            time.sleep(0.3)

    def call_brain(reason: str):
        """사건 하나를 두뇌에게 알린다 (두뇌가 바쁘면 쌓아 두었다가 끝나면 한 번에)."""
        with lock:
            S["pending"].append((reason, time.time()))
        wake.set()

    # ───────────── 손: 쉬지 않음 ─────────────
    def hand_loop():
        sess = requests.Session()
        hh: list[str] = []
        seen_ver = -1
        prev = None
        while not stop.is_set():
            with lock:
                goal, ver, overall, hold = S["goal"], S["ver"], S["overall"], S["hold"]
            if hold:
                time.sleep(0.2)
                continue
            if ver != seen_ver:
                hh, seen_ver = [], ver
            sub = goal or "Look at the screen and make progress toward the overall goal."
            t_loop = time.perf_counter()
            front()
            shot = grab()
            with lock:
                S["shot"], S["shot_t"] = shot, time.time()
            if prev is not None and hh:
                ch = fc.changed(prev, shot)
                hh[-1] += f" -> screen changed {ch:.0%}" + (" (NOTHING happened)" if ch < 0.01 else "")
                log.append(hh[-1])
                with lock:
                    S["no_effect"] = S["no_effect"] + 1 if ch < 0.01 else 0
                    ne = S["no_effect"]
                if ne == 4:
                    call_brain(f"the hand's last 4 actions changed nothing on screen (sub-goal: {sub})")
            locked = args.keys_only or fc.cursor_locked()
            try:
                t_h = time.perf_counter()
                d = hl.ask_hand(sess, args.hand_url, args.hand_model, hand_sys, overall, sub, fc.jpeg_b64(shot, (640, 360), 70), hh,
                                keys_only=locked)
                ms = (time.perf_counter() - t_h) * 1000
            except Exception as e:  # noqa: BLE001
                print(f"   [손] 오류 {e}")
                time.sleep(0.5)
                continue
            act = (d.get("action") or "").lower()
            with lock:
                S["hand_steps"] += 1
            tr.add("hand_act", shot, sub=sub, action=d, locked=locked, hist=hh[-6:], keys_only=locked,
                   ms=round(ms), ver=ver, fallback=not goal)
            print(f"   손[{sub[:28]}] {d.get('_raw', act)} ({ms:.0f}ms)")
            with lock:
                u = S["utter"]
                first = bool(u and not u.get("act_ms"))
                if first:
                    u["act_ms"] = round((time.time() - u["t_end"]) * 1000)
            if first:
                print(f"[음성] 말 끝 -> 손 첫 행동 {u['act_ms']}ms")
                tr.add("voice_first_act", None, text=u["text"], ms=u["act_ms"], action=d.get("_raw"))
            prev = shot
            if act == "done":
                why = d.get("say") or ""
                hh.append(f"done {why}")
                with lock:
                    nxt = S["then"]
                    if nxt and S["goal"] == goal:  # 다음 하위 목표가 있으면 두뇌 없이 바로 넘어감
                        S["goal"], S["then"], S["ver"], S["goal_t"] = nxt, "", S["ver"] + 1, time.time()
                    else:
                        nxt = ""
                tr.add("hand_done", None, sub=sub, why=why, promoted=bool(nxt))
                call_brain(f"the hand said done for '{sub}': {why}" + (f" (now doing the 'then' sub-goal: {nxt})" if nxt else ""))
                prev = None
                continue
            if act == "key":
                k = d.get("key") or ""
                if not fc.hold_key(k, 0.1):
                    hh.append(f"key {k} -> unknown key")
                    continue
                hh.append(f"key {k}")
                time.sleep(0.35)
            elif act in ("click", "double_click", "right_click") and not locked and d.get("xy"):
                x, y = L + d["xy"][0] * (R - L) // 1000, T + d["xy"][1] * (B - T) // 1000
                drive.glide(x, y)
                drive._send(drive._mouse(0x2))
                time.sleep(0.06)
                drive._send(drive._mouse(0x4))
                hh.append(f"{act} {d['xy'][0]},{d['xy'][1]}")
                time.sleep(0.3)
            elif act == "type" and not locked:
                drive.type_text(d.get("text") or "")
                hh.append(f"type {d.get('text')!r}")
            else:  # wait (또는 잠긴 커서에서 클릭) -> 잠깐 쉼
                hh.append("wait" if act == "wait" else f"{act} -> impossible, cursor locked; use keys")
                time.sleep(0.8)
                with lock:
                    S["idle_s"] += 0.8
            if not goal:
                with lock:
                    S["fallback_s"] += time.perf_counter() - t_loop

    # ───────────── 문지기 ─────────────
    def gate_loop():
        sess = requests.Session()
        last_t, gated, gated_goal = 0.0, None, ""
        while not stop.is_set():
            time.sleep(0.5)
            with lock:
                shot, st_t, goal = S["shot"], S["shot_t"], S["goal"]
                busy, since = S["brain_busy"], time.time() - S["last_brain"]
            if shot is None or st_t == last_t:
                continue
            last_t = st_t
            if not busy and since > args.refresh and S["last_brain"] > 0:
                call_brain(f"{since:.0f}s since your last plan (routine check)")
                continue
            if busy or not goal:
                continue
            # 화면이 2% 이상 바뀌었거나 하위 목표가 바뀐 때만 묻는다 (:8450 을 손과 나눠 쓰므로)
            if gated is not None and goal == gated_goal and fc.changed(gated, shot) < 0.02:
                continue
            gated, gated_goal = shot, goal
            body = {"model": args.gate_model, "temperature": 0, "max_tokens": 24, "stop": ["\n"],
                    "chat_template_kwargs": {"enable_thinking": False}, "structured_outputs": {"regex": GATE_REGEX},
                    "messages": [{"role": "system", "content": GATE_SYSTEM},
                                 {"role": "user", "content": [  # 글(잘 안 바뀜)을 그림보다 앞에: 앞부분 캐시 재사용
                                     {"type": "text", "text": f"Overall goal: {S['overall']}\nSub-goal the hand is doing: {goal}"},
                                     {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + fc.jpeg_b64(shot, (640, 360), 70)}}]}]}
            try:
                t0 = time.perf_counter()
                r = sess.post(args.hand_url.rstrip("/") + "/chat/completions", json=body, timeout=10)
                out = (r.json()["choices"][0]["message"]["content"] or "").strip()
                ms = (time.perf_counter() - t0) * 1000
            except Exception as e:  # noqa: BLE001
                print(f"   [문지기] 오류 {e}")
                continue
            tr.add("gate", None, out=out, ms=round(ms), sub=goal)
            if out.lower().startswith("brain"):
                print(f"   [문지기 {ms:.0f}ms] {out}")
                call_brain("gate: " + out.split(":", 1)[-1].replace("<reason>", "").strip())

    # ───────────── 두뇌: 긴 대화 하나 ─────────────
    msgs: list[dict] = [{"role": "system", "content": brain_sys}]
    prompt_tokens = [0]

    def trim():
        """대화가 길면 오래된 차례를 지우고, 남은 차례 중 마지막 2개 빼고는 그림을 뺀다 (이때만 캐시가 깨짐)."""
        keep = msgs[1:][-8:]
        while keep and keep[0]["role"] != "user":
            keep = keep[1:]
        for m in keep[:-2]:
            if isinstance(m["content"], list):
                m["content"] = [c for c in m["content"] if c.get("type") == "text"] + [{"type": "text", "text": "[screenshot omitted]"}]
        msgs[1:] = keep
        tr.add("brain_trim", None, before=prompt_tokens[0], turns_left=len(keep))
        print(f"   [두뇌] 대화 정리: {prompt_tokens[0]} 토큰 -> 차례 {len(keep)}개")

    voice_call = [False]

    def speak_ack(text: str):
        if not (args.voice and voice_call[0]):
            return
        ptt.speak(text)
        if listener[0]:
            listener[0].muted_until = ptt.SPEAK_UNTIL  # 자기 목소리 안 듣기
        with lock:
            u = S["utter"]
            if u and not u.get("ack_ms"):
                u["ack_ms"] = round((time.time() - u["t_end"]) * 1000)
                tr.add("voice_ack", None, text=u["text"], ms=u["ack_ms"], say=text)
                print(f"[음성] 말 끝 -> 대답 {u['ack_ms']}ms")

    listener = [None]

    def on_voice(text: str, t_end: float, stt_ms: float):
        print(f"[음성 {stt_ms:.0f}ms] {text}")
        tr.add("voice", None, text=text, stt_ms=round(stt_ms), t_end=round(t_end, 2))
        ov.user(text)
        with lock:
            if voice.is_stop(text):
                S["hold"], S["goal"], S["then"], S["ver"] = True, "", "", S["ver"] + 1
                S["abort"] = True
                print("[음성] 멈춤 -> 손 멈추고 다음 말을 기다림")
                return
            S["hold"], S["overall"], S["utter"] = False, text, {"text": text, "t_end": t_end}
            S["goal"], S["then"], S["ver"] = text, "", S["ver"] + 1  # 손은 날것의 말로 바로 시작
            S["pending"].insert(0, ("USER SAID: " + text, t_end))
            if S["brain_busy"]:
                S["abort"] = True
        wake.set()

    def set_goal(g: str, t_ev: float, t0: float):
        with lock:
            S["goal"], S["then"], S["ver"], S["goal_t"] = g, "", S["ver"] + 1, time.time()
            S["no_effect"] = 0
        lat = time.time() - t_ev
        print(f"[목표 {lat:.1f}s] {g}")
        ov.state("working", "손 실행 중")
        tr.add("goal", None, goal=g, event_to_goal_ms=round(lat * 1000), call_to_goal_ms=round((time.time() - t0) * 1000))
        with lock:
            u = S["utter"]
            if u and voice_call[0] and not u.get("goal_ms"):
                u["goal_ms"] = round((time.time() - u["t_end"]) * 1000)
                tr.add("voice_goal", None, text=u["text"], ms=u["goal_ms"], goal=g)
                print(f"[음성] 말 끝 -> 두뇌 목표 {u['goal_ms']}ms")

    def ask(sess, t_ev: float, pend, shot):
        body = {"model": args.model, "temperature": 0.2, "max_tokens": 4000, "stream": True,
                "cache_prompt": True, "id_slot": 0, "reasoning_effort": effort, "messages": msgs}
        ov.state("thinking", "두뇌 생각 중")
        t0 = time.time()
        content, reasoning, buf = "", "", ""
        said = [False]
        with lock:
            S["abort"] = False
        got_goal, timings, usage = False, {}, {}
        with sess.post(purl.rstrip("/") + "/chat/completions", json=body, timeout=180, stream=True) as r:
            if r.status_code >= 400:  # 본문을 보여야 원인(문맥 초과 등)을 안다
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            r.encoding = "utf-8"
            for raw in r.iter_lines(decode_unicode=True):
                if not raw or not raw.startswith("data: "):
                    continue
                data = raw[6:]
                if data.strip() == "[DONE]":
                    break
                j = json.loads(data)
                timings = j.get("timings") or timings
                usage = j.get("usage") or usage
                for c in j.get("choices") or []:
                    dl = c.get("delta") or {}
                    reasoning += dl.get("reasoning_content") or ""
                    piece = dl.get("content") or ""
                    content += piece
                    buf += piece
                    while "\n" in buf:  # 줄이 끝날 때마다: goal: 줄이면 바로 손에게
                        line, buf = buf.split("\n", 1)
                        m = re.match(r"\s*goal:\s*(.+)", line, re.I)
                        if m and not got_goal:
                            got_goal = True
                            set_goal(m.group(1).strip(), t_ev, t0)
                        m2 = re.match(r"\s*say:\s*(.+)", line, re.I)
                        if m2 and not said[0]:
                            said[0] = True
                            speak_ack(m2.group(1).strip())
                if S["abort"]:  # 사용자가 새로 말함: 이 생각은 버리고 바로 새 말을 처리
                    print("[두뇌] 사용자 말로 중단")
                    break
        lines = [x for x in content.strip().splitlines() if x.strip()]
        if not got_goal:  # 마지막 줄에 줄바꿈이 없었거나, 답이 생각 칸에 들어간 경우
            src = content if re.search(r"goal:", content, re.I) else reasoning
            gl = re.findall(r"^\s*goal:\s*(.+)$", src, re.I | re.M)
            if gl:
                set_goal(gl[-1].strip(), t_ev, t0)
                got_goal = True
        then = next((re.sub(r"^\s*then:\s*", "", x, flags=re.I) for x in lines if re.match(r"\s*then:", x, re.I)), "")
        say = next((re.sub(r"^\s*say:\s*", "", x, flags=re.I) for x in lines if re.match(r"\s*say:", x, re.I)), "")
        if then:
            with lock:
                S["then"] = then.strip()
        if say:
            ov.bot(say)
            if not said[0]:
                speak_ack(say)
        msgs.append({"role": "assistant", "content": content.strip() or "goal: (none)"})
        prompt_tokens[0] = usage.get("prompt_tokens") or (timings.get("prompt_n", 0) + timings.get("cache_n", 0)) or prompt_tokens[0]
        ms = (time.time() - t0) * 1000
        print(f"[두뇌 {ms/1000:.1f}s 입력{prompt_tokens[0]} 새로계산{timings.get('prompt_n')} 출력{timings.get('predicted_n')}] "
              f"{' / '.join(lines)[:200]}")
        hist.append(f"[{int(time.time()-t_start)}s] " + " / ".join(lines)[:220])
        tr.add("brain_call", shot, ms=round(ms), events=[r_ for r_, _ in pend], content=content, reasoning_chars=len(reasoning),
               got_goal=got_goal, prompt_tokens=prompt_tokens[0], prefilled=timings.get("prompt_n"),
               cached=timings.get("cache_n"), prefill_ms=timings.get("prompt_ms"), out_tokens=timings.get("predicted_n"),
               decode_tps=timings.get("predicted_per_second"), turns=len(msgs))

    def brain_loop():
        sess = requests.Session()
        last_img = None
        while not stop.is_set():
            if not wake.wait(0.3):
                continue
            wake.clear()
            with lock:
                pend, S["pending"] = S["pending"], []
                if not pend:
                    continue
                S["brain_busy"] = True
                goal, shot = S["goal"], S["shot"]
                voice_call[0] = any(r.startswith("USER SAID") for r, _ in pend)
            try:
                if shot is None:
                    shot = grab()
                t_ev = min(t for _, t in pend)
                text = ("Event: " + "; ".join(r for r, _ in pend) + "\n"
                        + f"Overall goal (Korean): {S['overall']}\n" + f"Current sub-goal: {goal or '(none yet)'}\n"
                        + "Hand's recent actions (oldest first):\n" + ("\n".join(log[-10:]) or "(none)"))
                content = [{"type": "text", "text": text}]
                ch = 1.0 if last_img is None else fc.changed(last_img, shot)
                if ch >= 0.02:
                    content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64(shot, (1280, 720))}})
                    if zoom:
                        W, H = shot.size
                        crop = shot.crop((int(zoom[0] * W), int(zoom[1] * H), int(zoom[2] * W), int(zoom[3] * H)))
                        k = min(3.0, 640 / max(1, crop.width))
                        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,"
                                                                           + b64(crop, (int(crop.width * k), int(crop.height * k)))}})
                    last_img = shot
                else:
                    content.append({"type": "text", "text": "(screen unchanged since your last look)"})
                msgs.append({"role": "user", "content": content})
                if prompt_tokens[0] > args.max_ctx:
                    trim()
                ask(sess, t_ev, pend, shot)
            except Exception as e:  # noqa: BLE001
                print(f"[두뇌] 오류: {e}")
                tr.add("brain_error", None, error=str(e)[:300], turns=len(msgs), prompt_tokens=prompt_tokens[0])
                if msgs[-1]["role"] == "user":
                    msgs.pop()
                if "HTTP 400" in str(e) or "context" in str(e).lower():  # 대화가 너무 길어졌다고 보고 줄인다
                    prompt_tokens[0] = args.max_ctx + 1
                    trim()
                with lock:
                    S["pending"] = pend + S["pending"]
                time.sleep(1)
            finally:
                with lock:
                    S["brain_busy"] = False
                    S["last_brain"] = time.time()
                    if S["pending"]:
                        wake.set()

    if args.voice:
        listener[0] = voice.Listener(on_level=ov.level, on_listening=lambda: ov.state("listening"), on_text=on_voice)
    threads = [threading.Thread(target=f, daemon=True) for f in (hand_loop, gate_loop, brain_loop)]
    call_brain("start: plan the first sub-goal")
    for t in threads:
        t.start()
    try:
        while time.time() - t_start < args.seconds:
            if stop.is_set() or stop_keys_down() or os.path.exists(fc.STOP_FILE):
                print("[멈춤 신호]")
                break
            time.sleep(0.2)
    finally:
        stop.set()
        try:
            os.remove(fc.STOP_FILE)
        except OSError:
            pass
        time.sleep(1.0)
        el = time.time() - t_start
        print(f"끝: {el:.0f}초, 손걸음 {S['hand_steps']}, 손 쉼 {S['idle_s']:.0f}s, 목표없이 {S['fallback_s']:.0f}s, 기록 {tr.dir}")
        tr.add("end", seconds=round(el), hand_steps=S["hand_steps"], idle_s=round(S["idle_s"]),
               fallback_s=round(S["fallback_s"]))
        if not args.no_learn and len(log) >= 5:
            try:
                p = fc.learn_skill(requests.Session(), purl, args.model, args.app, skill, [args.goal], list(log))
                print(f"[스킬] 저장: {p}")
            except Exception as e:  # noqa: BLE001
                print(f"[스킬] 실패: {e}")
        if not args.no_learn and len(hist) >= 20:
            try:
                p = reflect.reflect(requests.Session(), purl, args.model, args.app, args.goal, list(hist), "time ran out")
                print(f"[전략] 저장: {p}")
            except Exception as e:  # noqa: BLE001
                print(f"[전략] 실패: {e}")
        ov.state("done", "끝")
        time.sleep(1.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
