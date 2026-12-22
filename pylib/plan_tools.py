"""도면(그림)에서 건물 외곽을 기둥 칸 표로 읽고, 도면 위에 겹쳐 확인하고, 박스 목록으로 바꾸는 도구.
딥다이브의 python 단계에서 `from plan_tools import Plan` 으로 쓴다. 어떤 도면에나 쓰는 일반 도구(특정 도면 값 없음).

p = Plan(image, x=[("이름", mm), ...], y=[("이름", mm), ...], px={"이름": 눈금, ...})
  x: 왼쪽 → 오른쪽, y: 아래 → 위 (mm, 누적 좌표). px: 축마다 떨어진 줄 두 개 이상, see 와 같은 0~1000 눈금의 위치(x 줄은 가로, y 줄은 세로).
p.grid(out)                 이름 붙은 줄을 도면 위에 그림 → 인쇄된 줄과 겹치는지 확인
p.cells(out)                칸마다 번호(열 글자 + 아래부터 센 행 숫자)를 적은 도면 → 확대해 보며 안/밖을 정함
p.boxes(rows, cuts={})      rows: 위 줄부터 아래 줄까지 "0011.." 문자열(1 = 건물, 0 = 바깥). cuts: {"C2": [(x0,y0,x1,y1), ...]} 일부만 건물인 칸(mm)
p.overlay(boxes, out)       박스를 반투명으로 도면 위에 겹친 그림 (다시 볼 만한 칸도 적어 줌)
p.add_floor(name, boxes, z0, height, new=False)   만들 박스 목록 파일(D:\\freefall\\work\\pieces.json)에 이 층을 넣음(같은 이름이면 바꿔 씀)
"""
from __future__ import annotations

import json
import os
import re

from PIL import Image, ImageDraw, ImageFont


PIECES = os.path.join(os.environ.get("PLAN_WORK", r"D:\freefall\work"), "pieces.json")


def _font(size):
    for f in ("malgun.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def col_name(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


class Plan:
    def __init__(self, image, x, y, px):
        self.img = Image.open(image).convert("RGB")
        self.x, self.y = [(str(n), float(v)) for n, v in x], [(str(n), float(v)) for n, v in y]
        for ax, name in ((self.x, "x"), (self.y, "y")):
            if any(b[1] <= a[1] for a, b in zip(ax, ax[1:])):
                raise ValueError(f"{name}: positions must increase ({'left to right' if name == 'x' else 'bottom to top'})")
        W, H = self.img.size
        self.fx = self._fit([(v, px[n] * W / 1000) for n, v in self.x if n in px], "x")
        self.fy = self._fit([(v, px[n] * H / 1000) for n, v in self.y if n in px], "y")
        if self.fx[0] <= 0 or self.fy[0] >= 0:
            raise ValueError("px: x must grow to the right and model y must grow upward (upper lines have the smaller px)")
        r = self.fx[0] / -self.fy[0]
        print(f"scale: x {self.fx[0]:.5f} px/mm, y {-self.fy[0]:.5f} px/mm")
        print(f"CHECK same_scale {'ok' if 0.98 <= r <= 1.02 else 'FAIL (a px position, a label or a dimension is wrong)'}")

    @staticmethod
    def _fit(pts, name):
        if len(pts) < 2:
            raise ValueError(f"px: give at least two {name} lines that are far apart")
        n = len(pts)
        mv, mp = sum(v for v, _ in pts) / n, sum(p for _, p in pts) / n
        a = sum((v - mv) * (p - mp) for v, p in pts) / sum((v - mv) ** 2 for v, _ in pts)
        b = mp - a * mv
        for v, p in pts:
            if abs(a * v + b - p) > 12:
                print(f"CHECK px_{name} FAIL: line at {v:g} mm is {abs(a * v + b - p):.0f} px off the others")
        return a, b

    def X(self, mm):
        return self.fx[0] * mm + self.fx[1]

    def Y(self, mm):
        return self.fy[0] * mm + self.fy[1]

    def _lines(self, d, color, w):
        x0, x1 = self.X(self.x[0][1]), self.X(self.x[-1][1])
        y0, y1 = self.Y(self.y[-1][1]), self.Y(self.y[0][1])
        for _, v in self.x:
            d.line([self.X(v), y0, self.X(v), y1], fill=color, width=w)
        for _, v in self.y:
            d.line([x0, self.Y(v), x1, self.Y(v)], fill=color, width=w)

    def _w(self):
        return max(2, max(self.img.size) // 1200)

    def grid(self, out):
        im = self.img.copy()
        d, f = ImageDraw.Draw(im), _font(max(14, max(im.size) // 90))
        self._lines(d, (255, 0, 0), self._w())
        for n, v in self.x:
            d.text((self.X(v) + 4, self.Y(self.y[-1][1]) + 4), n, fill=(255, 0, 0), font=f)
        for n, v in self.y:
            d.text((self.X(self.x[0][1]) + 4, self.Y(v) + 4), n, fill=(255, 0, 0), font=f)
        im.save(out)
        print("saved", out, "- see it: every red line must lie on the printed line with the same label")

    def cells(self, out):
        im = self.img.copy()
        d, f = ImageDraw.Draw(im), _font(max(16, max(im.size) // 80))
        self._lines(d, (0, 120, 255), self._w())
        for i in range(len(self.x) - 1):
            for j in range(len(self.y) - 1):
                cx, cy = self.X((self.x[i][1] + self.x[i + 1][1]) / 2), self.Y((self.y[j][1] + self.y[j + 1][1]) / 2)
                t = f"{col_name(i)}{j + 1}"
                b = d.textbbox((cx, cy), t, font=f, anchor="mm")
                d.rectangle([b[0] - 3, b[1] - 3, b[2] + 3, b[3] + 3], fill=(255, 255, 160))
                d.text((cx, cy), t, fill=(200, 0, 0), font=f, anchor="mm")
        im.save(out)
        print(f"saved {out}: columns {col_name(0)}-{col_name(len(self.x) - 2)} left to right, rows 1-{len(self.y) - 1} bottom to top")

    def boxes(self, rows, cuts=None):
        cuts = cuts or {}
        nx, ny = len(self.x) - 1, len(self.y) - 1
        rows = [re.sub(r"\s", "", r) for r in rows]
        if len(rows) != ny or any(len(r) != nx or set(r) - {"0", "1"} for r in rows):
            raise ValueError(f"rows: need {ny} strings (top row first) of {nx} characters 0/1, got {[len(r) for r in rows]}")
        occ = [[c == "1" for c in r] for r in rows[::-1]]  # occ[j][i], j = 아래부터
        self._look_again(occ, cuts)
        out = []
        for name, rects in cuts.items():
            m = re.fullmatch(r"([A-Z]+)(\d+)", name.strip().upper())
            i, j = next(k for k in range(nx) if col_name(k) == m.group(1)), int(m.group(2)) - 1
            occ[j][i] = False
            for a, b, c, e in rects:
                if a < self.x[i][1] - 1 or c > self.x[i + 1][1] + 1 or b < self.y[j][1] - 1 or e > self.y[j + 1][1] + 1 or c <= a or e <= b:
                    raise ValueError(f"cuts {name}: ({a}, {b}, {c}, {e}) is not inside that cell")
                out.append((a, b, c, e))
        for j in range(ny):
            for i in range(nx):
                if not occ[j][i]:
                    continue
                i2 = i
                while i2 + 1 < nx and occ[j][i2 + 1]:
                    i2 += 1
                j2 = j
                while j2 + 1 < ny and all(occ[j2 + 1][k] for k in range(i, i2 + 1)):
                    j2 += 1
                for a in range(j, j2 + 1):
                    for k in range(i, i2 + 1):
                        occ[a][k] = False
                out.append((self.x[i][1], self.y[j][1], self.x[i2 + 1][1], self.y[j2 + 1][1]))
        area = sum((c - a) * (e - b) for a, b, c, e in out)
        print(f"boxes {len(out)}, area {area / 1e6:.1f} m2, x {min(b[0] for b in out):g}..{max(b[2] for b in out):g}, "
              f"y {min(b[1] for b in out):g}..{max(b[3] for b in out):g}")
        return [{"x0": a, "y0": b, "L": c - a, "W": e - b} for a, b, c, e in out]

    def _look_again(self, occ, cuts):
        """선이 아주 적은데 건물로, 선이 많은데 바깥으로 적은 칸을 알려 줌 (판정이 아니라 다시 볼 곳)."""
        g = self.img.convert("L").point(lambda v: 255 if v < 140 else 0)
        ink = {}
        for j in range(len(self.y) - 1):
            for i in range(len(self.x) - 1):
                x0, x1 = self.X(self.x[i][1]), self.X(self.x[i + 1][1])
                y0, y1 = self.Y(self.y[j + 1][1]), self.Y(self.y[j][1])
                mx, my = (x1 - x0) * .08, (y1 - y0) * .08  # 기둥 줄·치수선 둘레는 뺌
                h = g.crop((int(x0 + mx), int(y0 + my), int(x1 - mx), int(y1 - my))).resize((64, 64), Image.BOX)
                ink[(i, j)] = sum(h.getdata()) / (64 * 64 * 255)
        on = sorted(v for (i, j), v in ink.items() if occ[j][i])
        if not on:
            return
        mid = on[len(on) // 2]
        skip = {k.strip().upper() for k in cuts}
        nm = lambda i, j: f"{col_name(i)}{j + 1}"  # noqa: E731
        few = [nm(i, j) for (i, j), v in ink.items() if occ[j][i] and v < mid * .35 and nm(i, j) not in skip]
        many = [nm(i, j) for (i, j), v in ink.items() if not occ[j][i] and v > mid * .8 and nm(i, j) not in skip]
        if few:
            print("LOOK AGAIN, marked building but nearly empty (open court, terrace?):", " ".join(few))
        if many:
            print("LOOK AGAIN, marked outside but many lines (rooms, or only paving/planting?):", " ".join(many))

    def add_floor(self, name, boxes, z0, height, new=False):
        """new=True: 새 일의 첫 층 (예전 목록을 비우고 시작)"""
        os.makedirs(os.path.dirname(PIECES), exist_ok=True)
        try:
            with open(PIECES, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = []
        old = [] if new else old
        old = [p for p in old if isinstance(p, dict) and p.get("floor") != name]
        old += [{"floor": name, "name": f"{name}_{k + 1}", "x0": b["x0"], "y0": b["y0"], "z0": z0, "L": b["L"], "W": b["W"], "H": height}
                for k, b in enumerate(boxes)]
        old.sort(key=lambda p: (p.get("z0", 0), p.get("name", "")))
        with open(PIECES, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=1)
        print(f"PIECES {len(old)} in {PIECES}")
        for p in old:
            print(f"{p['name']}: 길이={p['L']:g} 너비={p['W']:g} 높이={p['H']:g} X={p['x0']:g} Y={p['y0']:g} Z={p['z0']:g}")

    def overlay(self, boxes, out):
        im = self.img.convert("RGBA")
        lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        for b in boxes:
            r = [self.X(b["x0"]), self.Y(b["y0"] + b["W"]), self.X(b["x0"] + b["L"]), self.Y(b["y0"])]
            d.rectangle(r, fill=(255, 0, 0, 60), outline=(255, 0, 0, 255), width=self._w() * 2)
        Image.alpha_composite(im, lay).convert("RGB").save(out)
        print("saved", out, "- see it whole and in close-ups: red must cover all of the building and nothing outside it")
