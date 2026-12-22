"""여러 층 건물 매스(덩어리) 3D 채점 (2026-12-22): 저장된 STL 이 정답 상자들의 합집합과 같은 모양인지.

usage: python -I mass_check.py <model.stl> --spec mass.json [render.png]
spec: {"boxes": [[x0, x1, y0, y1, z0, z1], ...]  (mm, 원점 = 건물 왼쪽 아래 바닥), "names": [...] (선택)}
- 크기(bbox) = 정답 bbox (±2%)
- 층마다 아래·가운데·위 단면을 300 mm 격자로 칠해 정답과 IoU ≥ 0.90 (스캔 도면을 눈으로 읽는 과제라 0.95 보다 느슨)
- 상자(덩어리)마다 가운데 높이 단면의 80% 이상이 채워져야 (빠진 동이 없게)
"""
import json
import sys

import numpy as np

import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 는 이 폴더를 안 봄
from stl_check import _load, read_stl, render, section

G = 300


def grid(sp):
    b = np.array(sp["boxes"], dtype=float)
    W, H = b[:, 1].max(), b[:, 3].max()
    X, Y = np.meshgrid(np.arange(G / 2, W, G), np.arange(G / 2, H, G))
    return b, W, H, X, Y


def want_at(b, z, X, Y):
    m = np.zeros_like(X, dtype=bool)
    for x0, x1, y0, y1, z0, z1 in b:
        if z0 < z < z1:
            m |= (X > x0) & (X < x1) & (Y > y0) & (Y < y1)
    return m


def check(path, sp):
    try:
        tris = read_stl(path)
    except FileNotFoundError:
        return {"ok": False, "note": "no file"}
    if len(tris) == 0:
        return {"ok": False, "note": "no triangles"}
    tris = _load(path)
    size = tris.reshape(-1, 3).max(0)
    b, W, H, X, Y = grid(sp)
    T = b[:, 5].max()
    levels = sorted(set(b[:, 4]) | set(b[:, 5]))
    ious, cache = [], {}
    for lo, hi in zip(levels, levels[1:]):
        for f in (0.15, 0.5, 0.85):
            z = lo + (hi - lo) * f
            want = want_at(b, z, X, Y)
            got = section(tris, z, X, Y)
            cache[round(z)] = got
            ious.append((round(z), float((got & want).sum() / max(1, (got | want).sum()))))
    names = sp.get("names") or [f"box{i}" for i in range(len(b))]
    missing = []
    for nm, (x0, x1, y0, y1, z0, z1) in zip(names, b):
        z = (z0 + z1) / 2
        got = cache.get(round(z))
        if got is None:
            got = section(tris, z, X, Y)
        c = (X > x0) & (X < x1) & (Y > y0) & (Y < y1)
        if c.sum() and (got & c).sum() / c.sum() < 0.8:
            missing.append(nm)
    iou = min(v for _, v in ious)
    size_ok = all(abs(g - w) <= w * 0.02 for g, w in zip(size, (W, H, T)))
    ok = bool(size_ok and iou >= 0.90 and not missing)
    return {"ok": ok, "iou": round(iou, 3), "size": [round(v) for v in size], "want_size": [round(W), round(H), round(T)],
            "iou_by_z": [[z, round(v, 3)] for z, v in ious], "missing": missing, "triangles": len(tris),
            "note": "ok" if ok else ("size wrong" if not size_ok else "missing blocks" if missing else "shape doesn't match")}


if __name__ == "__main__":
    a = sys.argv[1:]
    i = a.index("--spec")
    sp = json.load(open(a[i + 1], encoding="utf-8"))
    del a[i:i + 2]
    r = check(a[0], sp)
    print(json.dumps(r, ensure_ascii=False))
    if len(a) > 1 and r.get("note") not in ("no file", "no triangles"):
        _, W, H, _, _ = grid(sp)
        render(a[0], {"W": W, "H": H}, a[1])
