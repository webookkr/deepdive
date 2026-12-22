"""뱀파이어 크롤러 미니맵을 코드로 읽고 길을 찾는다 (모델 없이, 수 ms).

미니맵(북쪽이 위로 고정): 걸을 수 있는 칸 = 밝은 크림색, 벽 = 어두운 선/양피지, 나 = 파란 화살표.
- read(img): 걸을 수 있는 곳 지도, 내 위치, 바라보는 방향(N/E/S/W)
- next_move(img, target): 목표(미니맵 그림의 픽셀)까지 가장 짧은 길의 첫 한 칸 방향
두뇌가 '어디로'(미니맵 좌표)를 정하고, 이 코드가 '어떻게'(q/e/w)를 맡는다.
"""
from __future__ import annotations

from collections import deque

import numpy as np

TILE = 45.7  # 미니맵 한 칸 크기 (1920x1080 화면 기준 픽셀)
DIRS = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}
ORDER = ["N", "E", "S", "W"]


def walkable(a: np.ndarray) -> np.ndarray:
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    floor = (r > 200) & (b >= 138)
    icon = (r > 110) & (r < 185) & (g < 140) & (b < 75)  # 크림 위의 갈색 그림(해골·?·상자·보스)
    blue = (b > 180) & (r < 90)
    dark = (r < 70) & (g < 60) & (b < 45)  # 층 보스/출구 칸은 거의 검은 그림
    return floor | icon | blue | dark


def arrow(a: np.ndarray) -> tuple[float, float, str] | None:
    blue = (a[..., 2] > 180) & (a[..., 0] < 90)
    ys, xs = np.nonzero(blue)
    if len(xs) < 15:
        return None
    cx, cy = xs.mean(), ys.mean()
    # 화살표는 밑변 쪽이 무겁다: 무게중심 -> 테두리 상자 가운데 방향이 바라보는 방향
    vx = (xs.min() + xs.max()) / 2 - cx
    vy = (ys.min() + ys.max()) / 2 - cy
    face = ("E" if vx > 0 else "W") if abs(vx) > abs(vy) else ("S" if vy > 0 else "N")
    return float(cx), float(cy), face


def dist_field(mask: np.ndarray, tx: int, ty: int) -> np.ndarray:
    h, w = mask.shape
    D = np.full((h, w), np.inf)
    # 목표가 그림 위라 걸을 수 없는 점이면 가까운 걸을 수 있는 점으로
    if not mask[ty, tx]:
        ys, xs = np.nonzero(mask)
        k = int(((xs - tx) ** 2 + (ys - ty) ** 2).argmin())
        tx, ty = int(xs[k]), int(ys[k])
    q = deque([(tx, ty)])
    D[ty, tx] = 0
    while q:
        x, y = q.popleft()
        nd = D[y, x] + 1
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and mask[ny, nx] and D[ny, nx] > nd:
                D[ny, nx] = nd
                q.append((nx, ny))
    return D


def _clear(mask: np.ndarray, x0: float, y0: float, dx: int, dy: int) -> bool:
    """한 칸 앞으로 가는 직선 위가 모두 걸을 수 있는지 (벽 선이 끼면 False)."""
    h, w = mask.shape
    for s in range(4, int(TILE) + 1):
        x, y = int(round(x0 + dx * s)), int(round(y0 + dy * s))
        if not (0 <= x < w and 0 <= y < h) or not mask[y, x]:
            return False
    return True


def next_move(a: np.ndarray, tx: int, ty: int, blocked: set[str] | None = None) -> dict:
    """{'arrived': bool, 'dir': 'N'.., 'face': .., 'keys': [...], 'dist_tiles': float} 또는 {'error': ..}."""
    ar = arrow(a)
    if ar is None:
        return {"error": "no arrow (minimap not visible?)"}
    cx, cy, face = ar
    mask = walkable(a)
    D = dist_field(mask, tx, ty)
    here = D[int(cy), int(cx)]
    if not np.isfinite(here):
        return {"error": "target not reachable on the known map", "face": face}
    if here < TILE * 0.6:
        return {"arrived": True, "face": face, "dist_tiles": here / TILE}
    best, bd = None, here
    for name, (dx, dy) in DIRS.items():
        if blocked and name in blocked:
            continue
        ex, ey = int(round(cx + dx * TILE)), int(round(cy + dy * TILE))
        if not (0 <= ex < a.shape[1] and 0 <= ey < a.shape[0]):
            continue
        if _clear(mask, cx, cy, dx, dy) and D[ey, ex] < bd:
            best, bd = name, D[ey, ex]
    if best is None:
        # 목표가 바로 옆 칸의 그림(보스 문·상자 등)이면 그림 무늬 때문에 '벽'으로 보일 뿐: 그쪽으로 한 칸 들어간다
        vx, vy = tx - cx, ty - cy
        if max(abs(vx), abs(vy)) < TILE * 1.6 and min(abs(vx), abs(vy)) < TILE * 0.5:
            best = ("E" if vx > 0 else "W") if abs(vx) > abs(vy) else ("S" if vy > 0 else "N")
            if blocked and best in blocked:
                return {"error": "no step brings me closer", "face": face}
        else:
            return {"error": "no step brings me closer", "face": face}
    turn = (ORDER.index(best) - ORDER.index(face)) % 4
    keys = {0: [], 1: ["e"], 2: ["e", "e"], 3: ["q"]}[turn] + ["w"]
    return {"arrived": False, "dir": best, "face": face, "keys": keys, "dist_tiles": here / TILE}


if __name__ == "__main__":
    import sys

    from PIL import Image
    a = np.asarray(Image.open(sys.argv[1]).convert("RGB")).astype(int)
    print("arrow", arrow(a))
    for t in sys.argv[2:]:
        x, y = (int(v) for v in t.split(","))
        print(t, next_move(a, x, y))
