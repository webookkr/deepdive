"""빠른 손(GameScaling) + 느린 두뇌(Qwen4) 게임 조작 루프.

  python run_motor.py --app Hearthstone "전장 한 판 해줘"
  python run_motor.py --app notepad --dry-run --frames 3 "아무 키나 눌러"

1) 두뇌: 한국어 지시 → (Qwen4) 영어 게임 이름·규칙·조작키  → 손 모델의 시스템 프롬프트
2) 손: 대상 창 모니터 캡처(854x480) → GameScaling → 200 ms 묶음 → SendInput
   캡처·추론은 뒤 스레드, 실행은 앞 스레드에서 겹쳐 돌린다.
멈춤: 마우스를 움직이거나 Ctrl+Shift+Q, 또는 --seconds 초과.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "D:/freefall/ptt")

import requests  # noqa: E402
from PIL import ImageGrab  # noqa: E402

from gamescaling import GameScalingPolicy, PolicyConfig, build_system_prompt  # noqa: E402
from winexec import Executor, HumanTookOver, force_english  # noqa: E402

user32 = ctypes.windll.user32
FRAME = (854, 480)


def planner_url() -> str:
    env = os.environ.get("QDIVE_PLANNER_URL")
    if env:
        return env
    with open(os.path.expanduser("~/.config/freefall/config.toml"), "rb") as f:
        return tomllib.load(f)["base_urls"]["vllm"]


def plan(instruction: str, app: str, model: str) -> dict:
    """Qwen4: 한국어 지시 → 손 모델용 영어 game_name / rules / keys."""
    sys_msg = (
        "You configure a low-level game-playing motor model that only understands English. "
        "Given the user's instruction (often Korean) and the target app, reply with JSON only: "
        '{"game_name": str, "rules": str, "keys": {key: meaning}, "mouse_aim": bool}. '
        "rules: 3-8 short English lines: the goal for this session (from the instruction), how the game works, "
        "and concrete moves (e.g. 'To buy a minion, move the cursor onto it and drag it with LB held to your hand'). "
        'keys: e.g. {"LB": "select / drag a card", "W": "move forward"}. Each key must be exactly one of '
        "A-Z, zero..nine, One..Twelve (F-keys), LB RB MB, Up Down Left Right, "
        "Shift Ctrl Alt Tab Esc Space Enter Back. "
        "mouse_aim: true only for games where the mouse turns the camera (FPS/3D); false when it moves a cursor.")
    body = {"model": model, "temperature": 0.2, "max_tokens": 900,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": sys_msg},
                         {"role": "user", "content": f"app: {app}\ninstruction: {instruction}"}]}
    r = requests.post(planner_url().rstrip("/") + "/chat/completions", json=body, timeout=60)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"] or ""
    text = re.sub(r"(?s)<think>.*?</think>", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError(f"planner gave no JSON: {text[:300]}")
    return json.loads(m.group(0))


def find_window(app: str) -> int:
    from ptt import _app_windows  # 우리 기존 도우미 재사용
    hs = _app_windows(app)
    if not hs:
        raise SystemExit(f"'{app}' 창을 찾지 못함")
    return hs[0]


def monitor_rect(hwnd: int) -> tuple[int, int, int, int]:
    from live import _monitor_at_cursor
    return _monitor_at_cursor(hwnd)


def stop_keys_down() -> bool:
    return all(user32.GetAsyncKeyState(k) & 0x8000 for k in (0x11, 0x10, 0x51))  # Ctrl Shift Q


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("instruction")
    ap.add_argument("--app", required=True, help="대상 프로그램 exe 이름 (예: Hearthstone, notepad)")
    ap.add_argument("--motor-url", default=os.environ.get("QDIVE_MOTOR_URL", "http://127.0.0.1:8000/v1"))
    ap.add_argument("--planner-model", default="qwen4-35b-a3b-balanced")
    ap.add_argument("--rules", help="두뇌 대신 직접 준 JSON 파일 (game_name/rules/keys)")
    ap.add_argument("--relative", action="store_true", help="FPS식 상대 마우스 이동")
    ap.add_argument("--think", action="store_true", help="손 모델이 가끔 생각하게 (느려짐)")
    ap.add_argument("--dry-run", action="store_true", help="입력 없이 계획된 동작만 출력")
    ap.add_argument("--frames", type=int, default=0, help="이 횟수만 하고 끝 (0=무제한)")
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--temperature", type=float, default=0.7)
    args = ap.parse_args()

    hwnd = find_window(args.app)
    rect = monitor_rect(hwnd)
    t = time.perf_counter()
    cfg_rules = json.load(open(args.rules, encoding="utf-8")) if args.rules else plan(args.instruction, args.app, args.planner_model)
    print(f"[두뇌 {time.perf_counter() - t:.1f}s] {json.dumps(cfg_rules, ensure_ascii=False)[:400]}")
    keys = cfg_rules.get("keys") or {}
    if isinstance(keys, str):  # "- LB: 설명" 줄 형식도 받아준다
        keys = dict(m.groups() for m in re.finditer(r"(?m)^\s*-?\s*([A-Za-z0-9]+)\s*:\s*(.+)$", keys))
    system = build_system_prompt(cfg_rules["game_name"], rules=cfg_rules.get("rules"), key_bindings=keys,
                                 mouse_aim=bool(cfg_rules.get("mouse_aim", False)))

    policy = GameScalingPolicy(system, PolicyConfig(
        base_url=args.motor_url, reasoning=args.think, temperature=args.temperature, max_tokens=512 if args.think else 64,
        image_size=FRAME, jpeg_quality=85, history_len=4, timeout=10))
    if not policy.health_check():
        print(f"손 모델 서버에 연결 안 됨: {args.motor_url}")
        return 2

    if not args.dry_run:
        user32.SetForegroundWindow(hwnd)
        force_english(hwnd)
        time.sleep(0.2)
    ex = Executor(rect, relative=args.relative, dry_run=args.dry_run)
    q: queue.Queue = queue.Queue(maxsize=1)
    stop = threading.Event()

    def think_loop() -> None:
        while not stop.is_set():
            img = ImageGrab.grab(bbox=rect, all_screens=True)
            d = policy.act(img)
            q.put(d)

    threading.Thread(target=think_loop, daemon=True).start()
    start, n, lat = time.perf_counter(), 0, []
    try:
        while time.perf_counter() - start < args.seconds and (not args.frames or n < args.frames):
            if stop_keys_down():
                print("Ctrl+Shift+Q: 멈춤")
                break
            d = q.get()
            n += 1
            lat.append(d.latency_ms)
            a = d.action
            tag = "생각: " + d.reasoning[:80] if d.reasoning else ""
            print(f"#{n} {d.latency_ms:5.0f}ms mouse={tuple(round(v) for v in a.mouse)} "
                  f"keys={[g for g in a.steps if g]} {'ERR ' + d.error if d.error else ''}{tag}")
            ex.run(a)
            if args.dry_run and ex.log:
                print("   ", "; ".join(ex.log))
                ex.log.clear()
    except HumanTookOver as e:
        print(f"멈춤: {e}")
    finally:
        stop.set()
        ex.release_all()
    if lat:
        s = sorted(lat)
        print(f"동작 {n}개, 추론 중앙값 {s[len(s) // 2]:.0f}ms, 최대 {s[-1]:.0f}ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
