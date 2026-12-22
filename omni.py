"""빠른 경로: 말한 소리(wav) + 대상 앱 화면을 MiniCPM-o(워크스테이션)에 한 번에 보내
동작 줄(click/type/key/scroll/say)을 받고, 도우미가 그 앱 창에 직접 신호를 보내 실행한다.
받아쓰기·Freefall 계획 단계를 건너뛰어 0.5~1초 안에 움직이게 하려는 것.
(Freefall 백그라운드 신호는 크롬 페이지에 안 먹힘: 측정. 그래서 페이지 위젯에 직접 보낸다.)"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import io
import re
import time

import requests

import look

OMNI_URL = "https://<home-server>.<tailnet>:8445/v1/chat/completions"
OMNI_MODEL = "minicpmo"
SYSTEM = (
    "You control a Windows app for the user. You hear the user's spoken Korean command and see the app window. "
    "Reply ONLY with action lines, one per line, then stop:\n"
    "click X Y   (X Y on a 0-1000 grid over the screenshot, center of the target)\n"
    "type \"text\"   (types at the current cursor)\n"
    "key NAME   (enter, tab, backspace, escape, up, down, left, right, home, end, pageup, pagedown)\n"
    "scroll up | scroll down | scroll top | scroll bottom\n"
    "say \"짧은 한국어 답\"   (for questions: answer from what you see; do nothing else)\n"
    "done\n"
    "Do only what was asked, once. No explanations."
)

user32 = ctypes.windll.user32
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "backspace": 0x08, "escape": 0x1B, "esc": 0x1B,
      "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "delete": 0x2E, "space": 0x20}


def ask(wav: bytes, img, history: str = "") -> tuple[list[str], float]:
    im = img.copy()
    im.thumbnail((1280, 1280))
    b = io.BytesIO()
    im.convert("RGB").save(b, "JPEG", quality=80)
    sys_text = SYSTEM + (f"\nAlready done before (do not repeat): {history}" if history else "")
    t = time.time()
    r = requests.post(OMNI_URL, json={
        "model": OMNI_MODEL, "max_tokens": 80, "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": sys_text},
            {"role": "user", "content": [
                {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode(), "format": "wav"}},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()}},
            ]},
        ]}, timeout=20)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"] or ""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return lines, time.time() - t


def _children(top: int) -> list[tuple[int, wt.RECT]]:
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum(h, _):
        if user32.IsWindowVisible(h):
            r = wt.RECT()
            user32.GetWindowRect(h, ctypes.byref(r))
            out.append((h, r))
        return True

    user32.EnumChildWindows(top, enum, 0)
    return out


def _target_at(top: int, sx: int, sy: int) -> tuple[int, int, int]:
    """화면 좌표의 가장 작은 자식 창과 그 창 안 좌표 (가려져 있어도)."""
    best = None
    for h, r in _children(top):
        if r.left <= sx < r.right and r.top <= sy < r.bottom:
            area = (r.right - r.left) * (r.bottom - r.top)
            if best is None or area < best[0]:
                best = (area, h, r)
    if best:
        _, h, r = best
        return h, sx - r.left, sy - r.top
    pt = wt.POINT(sx, sy)
    user32.ScreenToClient(top, ctypes.byref(pt))
    return top, pt.x, pt.y


def _focus_widget(top: int) -> int:
    pw = look.page_widget(top)
    return pw[0] if pw else top


def execute(lines: list[str], top: int, speak=None) -> list[str]:
    """동작 줄을 실행하고 한 일 요약을 돌려준다."""
    did = []
    r = wt.RECT()
    user32.GetWindowRect(top, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    for line in lines:
        m = re.match(r"(double_)?click\s+(\d+)\s+(\d+)", line)
        if m:
            sx = r.left + int(int(m.group(2)) / 1000 * w)
            sy = r.top + int(int(m.group(3)) / 1000 * h)
            hw, cx, cy = _target_at(top, sx, sy)
            lp = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
            for _ in range(2 if m.group(1) else 1):
                user32.PostMessageW(hw, 0x0200, 0, lp)  # MOUSEMOVE
                user32.PostMessageW(hw, 0x0201, 1, lp)  # LBUTTONDOWN
                user32.PostMessageW(hw, 0x0202, 0, lp)  # LBUTTONUP
            did.append(line)
            time.sleep(0.15)
            continue
        m = re.match(r'type\s+"(.*)"', line)
        if m:
            hw = _focus_widget(top)
            for ch in m.group(1):
                user32.PostMessageW(hw, 0x0102, ord(ch), 1)  # WM_CHAR
            did.append(line)
            continue
        m = re.match(r"key\s+(\w+)", line)
        if m and m.group(1).lower() in VK:
            hw = _focus_widget(top)
            vk = VK[m.group(1).lower()]
            user32.PostMessageW(hw, 0x0100, vk, 1)
            if vk == 0x0D:
                user32.PostMessageW(hw, 0x0102, 13, 1)
            user32.PostMessageW(hw, 0x0101, vk, 0xC0000001)
            did.append(line)
            continue
        m = re.match(r"scroll\s+(up|down|top|bottom)", line)
        if m:
            look.wheel(top, {"up": -3, "down": 3, "top": -300, "bottom": 300}[m.group(1)])
            did.append(line)
            continue
        m = re.match(r'say\s+"?(.*?)"?$', line)
        if m:
            if speak:
                speak(m.group(1))
            did.append(line)
            continue
        if line.startswith("done"):
            break
    return did
