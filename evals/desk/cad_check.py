"""도면→CAD 과제 채점기 (2026-12-21).

과제: D:\\freefall\\desk\\in\\도면.png 를 CADCraft 에서 그려 DXF 로 저장.
CADCraft 에는 3D 보기·솔리드가 없어서(문서 gaps.md F24), 벽은 '두께(Thickness) 2700' 을 준 닫힌 사각형으로 세운다.
이 두께는 DXF group 39 로 저장되고 다른 CAD 에서 3D 벽으로 보인다.

채점:
  - 닫힌 LWPOLYLINE 들을 짝홀(XOR) 규칙으로 칠해 벽 영역을 만든다 (바깥 사각형 + 안쪽 사각형 = 고리 벽).
  - 기대 벽: 바깥 8000x6000 두께 200 고리 + 칸막이 (x 5000 근처, 두께 200, 문 900 틈).
    칸막이 x 위치와 문 위치는 50/100 mm 단위로 가장 잘 맞는 것을 고른다.
  - IoU >= 0.95, 벽 사각형이 모두 두께 2700 (±1) 이면 통과.
usage: python -I cad_check.py <file.dxf> [render.png]
"""
from __future__ import annotations

import json
import sys

import numpy as np

W, H, T, HT = 8000, 6000, 200, 2700
DOOR = 900
G = 50  # 격자 mm
SPEC: dict | None = None  # --spec plan.json: 정확한 벽 목록으로 채점 (make_plan2.py)


def polylines(path: str) -> list[dict]:
    """LWPOLYLINE 의 꼭짓점·닫힘·두께를 읽음 (ENTITIES 구역만)."""
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]
    out, cur, in_ent = [], None, False
    for code, val in pairs:
        if code == "2" and val == "ENTITIES":
            in_ent = True
        if code == "0":
            if cur:
                out.append(cur)
                cur = None
            if val == "ENDSEC":
                in_ent = False
            if in_ent and val == "LWPOLYLINE":
                cur = {"pts": [], "closed": False, "thick": 0.0}
            continue
        if cur is None:
            continue
        if code == "70":
            cur["closed"] = bool(int(val) & 1)
        elif code == "39":
            cur["thick"] = float(val)
        elif code == "10":
            cur["pts"].append([float(val), None])
        elif code == "20" and cur["pts"]:
            cur["pts"][-1][1] = float(val)
    if cur:
        out.append(cur)
    return out


def _grid():
    w, h = (SPEC["W"], SPEC["H"]) if SPEC else (W, H)
    nx, ny = w // G + 40, h // G + 40  # 여유 1000 mm 씩
    xs = -1000 + (np.arange(nx) + 0.5) * G
    ys = -1000 + (np.arange(ny) + 0.5) * G
    return np.meshgrid(xs, ys)


def fill(polys: list[dict], union: bool = False) -> np.ndarray:
    """union=False: 짝홀(바깥 사각형 안에 안쪽 사각형 = 고리). union=True: 벽 사각형을 합침(같은 벽 두 번 그려도 그대로)."""
    X, Y = _grid()
    m = np.zeros(X.shape, bool)
    for p in polys:
        pts = p["pts"]
        if len(pts) < 3:
            continue
        inside = np.zeros(X.shape, bool)
        j = len(pts) - 1
        for i in range(len(pts)):  # 짝홀 점-다각형 판정
            xi, yi = pts[i]
            xj, yj = pts[j]
            cond = (yi > Y) != (yj > Y)
            with np.errstate(divide="ignore", invalid="ignore"):
                xc = (xj - xi) * (Y - yi) / (yj - yi) + xi
            inside ^= cond & (X < xc)
            j = i
        if union:
            m |= inside
        else:
            m ^= inside
    return m


def duplicates(polys: list[dict]) -> int:
    keys = [tuple(sorted((round(x), round(y)) for x, y in p["pts"])) for p in polys]
    return len(keys) - len(set(keys))


def expected(px: int, door_y: int) -> np.ndarray:
    X, Y = _grid()
    outer = (X > 0) & (X < W) & (Y > 0) & (Y < H)
    inner = (X > T) & (X < W - T) & (Y > T) & (Y < H - T)
    part = (X > px) & (X < px + T) & (Y > T) & (Y < H - T) & ~((Y > door_y) & (Y < door_y + DOOR))
    return (outer & ~inner) | part


def expected_spec(sp: dict) -> np.ndarray:
    X, Y = _grid()
    w, h, t = sp["W"], sp["H"], sp["t"]
    if sp.get("ring", True):
        m = ((X > 0) & (X < w) & (Y > 0) & (Y < h)) & ~((X > t) & (X < w - t) & (Y > t) & (Y < h - t))
    else:  # 바깥 벽도 walls 에 다 있음 (L자 집 등)
        m = np.zeros_like(X, dtype=bool)
    for x0, y0, x1, y1 in sp["walls"]:
        m |= (X > x0) & (X < x1) & (Y > y0) & (Y < y1)
    return m


def check(path: str) -> dict:
    if SPEC:
        try:
            polys = [p for p in polylines(path) if p["closed"]]
        except FileNotFoundError:
            return {"ok": False, "note": "no file"}
        # 벽 목록(spec) 채점은 합집합: 같은 벽을 두 번 그리면 짝홀로는 지워져 0점이 됨 (2026-12-22, hardL5).
        # 두 번 그린 건 따로 'duplicates' 로 알림(모델 실수지만 모양은 같음)
        got = fill(polys, union=not SPEC.get("ring", True)) if polys else None
        if got is None:
            return {"ok": False, "note": "no closed polylines", "polys": 0}
        e = expected_spec(SPEC)
        iou = float((got & e).sum() / max(1, (got | e).sum()))
        X, Y = _grid()
        weak = [w for w in SPEC["walls"] if ((c := (X > w[0]) & (X < w[2]) & (Y > w[1]) & (Y < w[3])).sum()
                                             and (got & c).sum() / c.sum() < 0.9)]
        ht = SPEC.get("height", HT)
        thick_ok = all(abs(p["thick"] - ht) <= 1 for p in polys)
        ok = bool(iou >= 0.95 and thick_ok and not weak)
        return {"ok": ok, "iou": round(iou, 3), "polys": len(polys), "duplicates": duplicates(polys),
                "thickness": sorted({round(p["thick"]) for p in polys}),
                "missing_walls": weak, "missing_cells": int((e & ~got).sum()), "extra_cells": int((got & ~e).sum()),
                "note": "ok" if ok else ("missing walls" if weak else "walls don't match the plan" if iou < 0.95 else "thickness wrong")}
    try:
        polys = [p for p in polylines(path) if p["closed"]]
    except FileNotFoundError:
        return {"ok": False, "note": "no file"}
    if not polys:
        return {"ok": False, "note": "no closed polylines", "polys": 0}
    got = fill(polys)
    best = (0.0, 0, 0)
    for px in range(4800, 5101, 50):
        for dy in range(T, H - T - DOOR + 1, 100):
            e = expected(px, dy)
            iou = (got & e).sum() / max(1, (got | e).sum())
            if iou > best[0]:
                best = (float(iou), px, dy)
    thick_ok = all(abs(p["thick"] - HT) <= 1 for p in polys)
    thicks = sorted({round(p["thick"]) for p in polys})
    ok = best[0] >= 0.95 and thick_ok
    return {"ok": ok, "iou": round(best[0], 3), "partition_x": best[1], "door_y": best[2],
            "polys": len(polys), "thickness": thicks,
            "note": ("ok" if ok else ("walls don't match the plan" if best[0] < 0.95
                                      else "thickness is not 2700 on every wall"))}


def render(path: str, out: str) -> None:
    """두께를 가진 벽을 등각(isometric) 그림으로: CADCraft 에 3D 보기가 없어서 결과 확인용."""
    from PIL import Image, ImageDraw

    polys = [p for p in polylines(path) if p["closed"] and len(p["pts"]) >= 3]
    S = 0.07

    def iso(x, y, z):
        return (700 + (x - y) * 0.866 * S, 780 - (x + y) * 0.5 * S - z * S)

    img = Image.new("RGB", (1400, 900), (24, 28, 36))
    d = ImageDraw.Draw(img)
    faces = []
    for p in polys:
        h = p["thick"] or 0
        pts = p["pts"]
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            faces.append((a[0] + b[0] + a[1] + b[1], 0,
                          [iso(a[0], a[1], 0), iso(b[0], b[1], 0), iso(b[0], b[1], h), iso(a[0], a[1], h)]))
    tops = [[iso(x, y, p["thick"] or 0) for x, y in p["pts"]] for p in polys]
    faces.sort(key=lambda f: -f[0])  # 먼 면부터
    for _, _, poly in faces:
        d.polygon(poly, fill=(120, 135, 160), outline=(30, 30, 40))
    for poly in tops:
        d.polygon(poly, outline=(230, 230, 240))
    d.text((20, 20), "walls with thickness (isometric view of the saved DXF)", fill=(220, 220, 220))
    img.save(out)


if __name__ == "__main__":
    if "--spec" in sys.argv:
        i = sys.argv.index("--spec")
        SPEC = json.load(open(sys.argv[i + 1], encoding="utf-8"))
        del sys.argv[i:i + 2]
    r = check(sys.argv[1])
    print(json.dumps(r, ensure_ascii=False))
    if len(sys.argv) > 2:
        render(sys.argv[1], sys.argv[2])
