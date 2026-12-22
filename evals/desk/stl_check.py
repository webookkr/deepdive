"""3D 벽 채점 (2026-12-21): 저장된 STL 이 평면도 spec 의 벽을 높이만큼 올린 입체인지.

usage: python -I stl_check.py <model.stl> --spec plan.json [render.png]
- 크기(bbox) = W × H × 높이 (±1%), 그리고
- 높이 10%·50%·90% 단면을 각각 50 mm 격자로 칠해서 정답 벽과 IoU ≥ 0.95.
STL 은 mm 단위로 본다 (m 로 저장됐으면 1000배 해서 다시 봄).
"""
import json
import struct
import sys

import numpy as np

G = 50


def read_stl(path: str) -> np.ndarray:
    b = open(path, "rb").read()
    if len(b) >= 84:
        n = struct.unpack("<I", b[80:84])[0]
        if 84 + n * 50 == len(b):
            a = np.frombuffer(b[84:], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), count=n)
            return a["v"].astype(np.float64)
    tris, cur = [], []
    for line in b.decode("utf-8", "replace").splitlines():
        p = line.split()
        if p[:1] == ["vertex"]:
            cur.append([float(x) for x in p[1:4]])
            if len(cur) == 3:
                tris.append(cur)
                cur = []
    return np.array(tris, dtype=np.float64)


def expected(sp):
    w, h, t = sp["W"], sp["H"], sp["t"]
    xs = np.arange(G / 2, w, G)
    ys = np.arange(G / 2, h, G)
    X, Y = np.meshgrid(xs, ys)
    if sp.get("ring", True):
        m = ~((X > t) & (X < w - t) & (Y > t) & (Y < h - t))
    else:
        m = np.zeros_like(X, dtype=bool)
    for x0, y0, x1, y1 in sp["walls"]:
        m |= (X > x0) & (X < x1) & (Y > y0) & (Y < y1)
    return m, X, Y


def section(tris, z, X, Y):
    """z 높이 단면을 격자에 칠함. 가로(+x) 광선 감김수: 면의 바깥 법선 n_x<0 이면 들어감 +1, >0 이면 나감 -1.
    상자 여러 개가 겹쳐도(벽마다 따로 만든 입체) 합집합이 됨."""
    segs, sg = [], []
    for t in tris:
        d = t[:, 2] - z
        pts = []
        for k in range(3):
            a, b = t[k], t[(k + 1) % 3]
            da, db = d[k], d[(k + 1) % 3]
            if (da < 0) != (db < 0):
                f = da / (da - db)
                pts.append(a[:2] + f * (b[:2] - a[:2]))
        if len(pts) == 2:
            nx = np.cross(t[1] - t[0], t[2] - t[0])[0]
            if abs(nx) > 1e-9:
                segs.append(pts)
                sg.append(1 if nx < 0 else -1)
    inside = np.zeros_like(X, dtype=bool)
    if not segs:
        return inside
    S = np.array(segs)
    sg = np.array(sg)
    x1, y1, x2, y2 = S[:, 0, 0], S[:, 0, 1], S[:, 1, 0], S[:, 1, 1]
    for r in range(X.shape[0]):
        y = Y[r, 0]
        c = (np.minimum(y1, y2) <= y) & (np.maximum(y1, y2) > y) & (y1 != y2)
        if not c.any():
            continue
        xc = x1[c] + (y - y1[c]) * (x2[c] - x1[c]) / (y2[c] - y1[c])
        o = np.argsort(xc)
        xc, w = xc[o], np.cumsum(sg[c][o])
        idx = np.searchsorted(xc, X[r]) - 1
        inside[r] = (idx >= 0) & (w[np.clip(idx, 0, None)] > 0)
    return inside


def _weak_walls(sp, got, X, Y):
    """정답 벽 조각마다 90% 이상 칠해졌는지. 모자란 벽의 [x0,y0,x1,y1] 목록."""
    out = []
    for w in sp["walls"]:
        x0, y0, x1, y1 = w
        c = (X > x0) & (X < x1) & (Y > y0) & (Y < y1)
        if c.sum() and (got & c).sum() / c.sum() < 0.9:  # noqa
            out.append(w)
    return out


def _load(path):
    tris = read_stl(path)
    lo = tris.reshape(-1, 3).min(0)
    if (tris.reshape(-1, 3).max(0) - lo).max() < 100:  # 미터로 저장됨
        tris, lo = tris * 1000, lo * 1000
    return tris - lo  # 원점 = 왼쪽 아래 바닥


def check(path, sp):
    try:
        tris = read_stl(path)
    except FileNotFoundError:
        return {"ok": False, "note": "no file"}
    if len(tris) == 0:
        return {"ok": False, "note": "no triangles"}
    tris = _load(path)
    size = tris.reshape(-1, 3).max(0)
    m, X, Y = expected(sp)
    ht = sp["height"]
    ious = []
    for zf in (0.1, 0.5, 0.9):  # 아래·가운데·위 단면이 모두 벽 모양이어야 (높이가 다 차야)
        got = section(tris, ht * zf, X, Y)
        ious.append(float((got & m).sum() / max(1, (got | m).sum())))
        if zf == 0.5:
            got_mid = got
    iou = min(ious)
    weak = _weak_walls(sp, got_mid, X, Y)
    size_ok = (abs(size[0] - sp["W"]) <= sp["W"] * 0.01 and abs(size[1] - sp["H"]) <= sp["H"] * 0.01
               and abs(size[2] - ht) <= ht * 0.01)
    ok = bool(size_ok and iou >= 0.95 and not weak)
    return {"ok": ok, "iou": round(iou, 3), "size": [round(v) for v in size], "iou_low_mid_top": [round(v, 3) for v in ious],
            "triangles": len(tris), "missing_walls": weak,
            "note": "ok" if ok else ("size wrong" if not size_ok else "missing walls" if weak else "walls don't match")}


def render(path, sp, out):
    from PIL import Image, ImageDraw
    tris = _load(path)
    s = 1000 / max(sp["W"], sp["H"]) * 0.7

    def P(p):
        return (500 + (p[0] - p[1]) * 0.866 * s, 760 - (p[0] + p[1]) * 0.5 * s - p[2] * s)

    im = Image.new("RGB", (1000, 900), "white")
    d = ImageDraw.Draw(im)
    key = [(t[:, 0] + t[:, 1]).mean() - t[:, 2].mean() * 0.01 for t in tris]
    for i in np.argsort(key)[::-1]:
        t = tris[i]
        n = np.cross(t[1] - t[0], t[2] - t[0])
        ln = np.linalg.norm(n) or 1
        sh = int(110 + 110 * abs(n[2] / ln) + 30 * abs(n[0] / ln))
        d.polygon([P(p) for p in t], fill=(sh, sh, min(255, sh + 30)), outline=(70, 70, 90))
    im.save(out)


if __name__ == "__main__":
    a = sys.argv[1:]
    i = a.index("--spec")
    sp = json.load(open(a[i + 1], encoding="utf-8"))
    del a[i:i + 2]
    r = check(a[0], sp)
    print(json.dumps(r, ensure_ascii=False))
    if len(a) > 1 and r.get("note") not in ("no file", "no triangles"):
        render(a[0], sp, a[1])
