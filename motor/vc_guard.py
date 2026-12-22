"""Vampire Crawlers: keep the agent from abandoning a run through the pause menu.

The pause menu shows four buttons along the bottom (blue 이어서 하기 / blue 마을로 나가기 /
red 메인 메뉴 / red 중지).  '마을로 나가기' then asks '예/아니요' (green 예 is preselected).
On 2026-12-20 the hand pressed d, enter, enter there and threw away a floor-3 run.
check() looks at fixed screen spots (1920x1080 left monitor) by colour, and back_out()
returns to the dungeon with keys only.
"""
from __future__ import annotations

import time

import numpy as np
from PIL import ImageGrab

# (x0, y0, x1, y1) in full-resolution pixels of the 1920x1080 primary monitor
PAUSE_LEFT = (445, 1004, 560, 1036)    # 이어서 하기 (blue); 마을 설정창의 확인 버튼(570~816)과 안 겹치게
PAUSE_RIGHT = (1360, 1004, 1470, 1036)  # 중지 (red); 마을 설정창의 중지(1100~1350)와 안 겹치게
DLG_NO = (700, 696, 920, 744)          # 아니요 (red)
DLG_YES = (995, 696, 1215, 744)        # 예 (green)


def _frac(img: np.ndarray, box, kind: str) -> float:
    x0, y0, x1, y1 = box
    a = img[y0:y1, x0:x1].astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    if kind == "blue":
        m = (b > 140) & (r < 90) & (g < 110)
    elif kind == "red":
        m = (r > 170) & (g < 90) & (b < 70)
    else:  # green
        m = (g > 140) & (r < 120) & (b < 120)
    return float(m.mean())


def check(img=None) -> str:
    """'dialog' (quit confirm), 'pause' (pause menu), or '' (neither)."""
    if img is None:
        img = ImageGrab.grab(bbox=(0, 0, 1920, 1080), all_screens=True)
    a = np.asarray(img.convert("RGB"))
    if a.shape[0] != 1080 or a.shape[1] != 1920:
        a = np.asarray(img.convert("RGB").resize((1920, 1080)))
    if _frac(a, DLG_NO, "red") > 0.35 and _frac(a, DLG_YES, "green") > 0.35:
        return "dialog"
    if _frac(a, PAUSE_LEFT, "blue") > 0.35 and _frac(a, PAUSE_RIGHT, "red") > 0.35:
        return "pause"
    return ""


def back_out(hold_key, max_rounds: int = 4) -> str:
    """Leave the quit dialog / pause menu and return to the run. Returns what was found."""
    found = ""
    rounds_on_pause = 0
    for _ in range(max_rounds):
        s = check()
        if not s:
            return found
        found = found or s
        if s == "dialog":
            hold_key("a", 0.1)      # 예 -> 아니요
            time.sleep(0.25)
            hold_key("enter", 0.1)
        elif rounds_on_pause >= 1:   # a a a enter 로 안 닫히면 esc
            hold_key("esc", 0.1)
        else:
            for _ in range(3):      # far left = 이어서 하기
                hold_key("a", 0.1)
                time.sleep(0.15)
            hold_key("enter", 0.1)
        if s == "pause":
            rounds_on_pause += 1
        time.sleep(1.0)
    return found


if __name__ == "__main__":
    print(check() or "none")
