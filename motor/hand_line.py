"""작은 손 모델(예: Qwen3.5-4B, :8450)용 한 줄 답 형식.
JSON 대신 'key enter' 같은 한 줄만 받는다 -> 출력이 짧아 빠르고(0.4~0.5초), 4B 모델이 형식을 덜 틀린다.
좌표도 직접 받으므로(0~1000) UI-Venus를 한 번 덜 부른다.
돌려주는 dict 모양은 fast_click.ask_planner 와 같다 (click 은 'xy' 가 추가됨)."""
from __future__ import annotations

import re

KEY_NAMES = {"enter", "space", "esc", "escape", "tab", "backspace", "up", "down", "left", "right",
             "home", "end", "pageup", "pagedown", "delete", "shift", "ctrl", "alt"}

HAND_LINE_SYSTEM = """You are the fast HAND of a computer agent. A planner gives you one sub-goal.
Look at the screenshot and output exactly ONE next action on ONE line, nothing else:
  key NAME          press a key or combo, e.g. key w / key enter / key space / key ctrl+c
  click X Y         left-click at X Y on a 0-1000 grid of the screenshot
  double_click X Y
  drag X Y X2 Y2    press at X Y, move to X2 Y2, release (e.g. buy a card by dragging it to your hand)
  type TEXT         type text into a focused text field (never use type for single keys)
  wait              the screen is still animating
  done REASON       the sub-goal is finished or impossible (short reason)
Keys like enter, space, esc, w, a, s, d, q, e are ALWAYS 'key', never 'type'."""

KEYS_ONLY_REGEX = r"(key (enter|space|esc|tab|backspace|up|down|left|right|[a-z0-9])|wait|done [^\n]{0,40})"
KEYS_ONLY_LINE = "\nThe mouse is locked in this app: use only 'key', 'wait' or 'done'."


def build_hand_system(guide: str, skill: str) -> str:
    parts = [HAND_LINE_SYSTEM]
    if guide:
        parts.append("App guide (trust it):\n" + guide)
    if skill:
        parts.append("Lessons from earlier sessions:\n" + skill)
    return "\n\n".join(parts)


def parse(line: str) -> dict:
    s = line.strip().strip("`").strip()
    m = re.match(r"([a-z_]+)\s*(.*)", s, re.I)
    if not m:
        return {"action": "wait", "say": f"(못 알아들음: {s[:40]})"}
    act, rest = m.group(1).lower(), m.group(2).strip()
    if act == "drag":
        n = [min(int(v), 1000) for v in re.findall(r"\d+", rest)[:4]]
        if len(n) == 4:
            return {"action": "drag", "xy": (n[0], n[1]), "xy2": (n[2], n[3]), "target": rest}
        return {"action": "wait", "say": f"(드래그 좌표 부족: {s[:40]})"}
    if act in ("click", "double_click", "right_click"):
        nums = [int(n) for n in re.findall(r"\d+", rest)[:2]]
        if len(nums) == 2:
            return {"action": act, "xy": (min(nums[0], 1000), min(nums[1], 1000)), "target": f"{nums[0]},{nums[1]}"}
        return {"action": "wait", "say": f"(좌표 없음: {s[:40]})"}
    if act == "type":
        t = rest.strip("\"'")
        if t.lower() in KEY_NAMES or len(t) == 1:  # 'type enter' / 'type w' -> 키로 바로잡기
            return {"action": "key", "key": t.lower()}
        return {"action": "type", "text": t}
    if act == "key":
        return {"action": "key", "key": rest.split()[0].lower() if rest else ""}
    if act == "done":
        return {"action": "done", "say": rest}
    return {"action": "wait"}


def ask_hand(sess, url: str, model: str, system: str, goal: str, sub: str, shot_b64: str,
             history: list[str], keys_only: bool = False) -> dict:
    hist = "\n".join(history[-6:]) or "(none yet)"
    body = {"model": model, "temperature": 0.1, "max_tokens": 24, "stop": ["\n"],
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": [
                             {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + shot_b64}},
                             {"type": "text", "text": f"Overall goal: {goal}\nSub-goal (do only this): {sub}\n"
                                                      f"Your last actions:\n{hist}" + (KEYS_ONLY_LINE if keys_only else "")}]}]}
    if keys_only:  # 4B 모델은 '마우스 잠김' 말을 무시하고 click 을 낸다 -> 서버에서 형식 자체를 막는다
        body["structured_outputs"] = {"regex": KEYS_ONLY_REGEX}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=15)
    r.raise_for_status()
    line = (r.json()["choices"][0]["message"]["content"] or "").strip().splitlines()
    d = parse(line[0] if line else "")
    d["_raw"] = line[0] if line else ""
    return d
