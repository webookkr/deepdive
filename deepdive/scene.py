"""What is on the screen at a given moment: takes the events of the work, gives back pictures and their places.
The Windows overlay shows them; nothing here knows about windows."""
from __future__ import annotations

import math

from . import glow


class Scene:
    def __init__(self, w: int, h: int, lang: str = "ko", bottom: int = 0):
        glow.language(lang)
        self.w, self.h, self.low, self.ko = w, h, h - bottom, lang == "ko"
        self.u = max(10.0, min(26.0, w / 122))
        self.sparks = glow.Sparks(self.u)
        self.busy, self.moving, self.role, self.say, self.thinks, self.plan, self.keys, self.fly = False, False, "boss", "", False, (), [], None
        self.p, self.box, self.stop, self.over, self.tip = [w * .5, h * .55], None, None, 0.0, ""

    def recv(self, kind: str, m: dict, now: float) -> None:
        if kind == "start":
            self.busy, self.over, self.role, self.say, self.thinks, self.plan, self.tip, self.box = True, 0.0, "boss", "할 일을 살펴보고 있어요" if self.ko else "Looking at the request", True, (), "", None
        elif kind == "think":
            self.thinks = True
            self.role = m.get("who") or self.role
        elif kind == "plan":
            self.plan = tuple(m.get("steps") or ())[:6]
        elif kind == "role":
            self.role, self.say, self.plan = m.get("who", self.role), m.get("text", ""), ()
        elif kind == "word":
            self.say, self.thinks, self.role = m.get("text", ""), False, m.get("who") or self.role
            if "left" in m:
                self.plan = tuple(m["left"])[:6]
        elif kind == "point":
            self.role, self.thinks, self.tip = m.get("who") or self.role, False, m.get("text") or self.tip
            if m.get("box"):
                self.box = m["box"]
            if m.get("x") is not None:
                self._go(m["x"], m["y"], now)
            if m.get("keys"):
                self.keys = [k for k in self.keys if now - k[1] < 2.6][-5:] + [(k, now + i * .1) for i, k in enumerate(m["keys"][:6])]
        elif kind == "question":
            self.role, self.thinks, self.say = "boss", False, "확인을 기다려요 (딥다이브 창)" if self.ko else "Waiting for you (DeepDive window)"
        elif kind == "end":
            self.thinks, self.plan, self.role, self.tip = False, (), "boss", ""
            self.say = " ".join((m.get("say") or ("끝났어요" if self.ko else "Finished")).split())
            self.over = now + 6

    def _go(self, x: float, y: float, now: float) -> None:
        a = tuple(self.p)
        n = (-(y - a[1]), x - a[0])
        self.fly = (a, ((a[0] + x) / 2 + n[0] * .2, (a[1] + y) / 2 + n[1] * .2), (x, y), now, .2 + math.hypot(x - a[0], y - a[1]) / 3200)

    def draw(self, now: float) -> list:
        """[(layer, picture, x, y, alpha)], from the bottom up; an empty list when nothing is to be seen."""
        if self.over and now > self.over:
            self.busy, self.over = False, 0.0
        if not self.busy:
            self.moving, self.stop = False, None
            return []
        u, out, role = self.u, [], self.role
        self.moving = bool(self.fly)
        if self.fly:
            a, c, b, t0, dur = self.fly
            v = min(1.0, max(0.0, (now - t0) / dur))
            e = 4 * v ** 3 if v < .5 else 1 - (-2 * v + 2) ** 3 / 2
            self.p = [(1 - e) ** 2 * a[i] + 2 * (1 - e) * e * c[i] + e * e * b[i] for i in (0, 1)]
            self.sparks.trail(*self.p, now)
            if v >= 1:
                self.fly = None
                self.sparks.ring(*b, now, 1.2)
        x0, y0, x1, y1 = self.box or (0, 0, self.w, self.h)
        t = int(u * 2.6)
        if x1 - x0 > 200 and y1 - y0 > 120:
            for i, (im, at) in enumerate(zip(glow.edge(role, x1 - x0, y1 - y0, u), ((x0, y0), (x0, y1 - t), (x0, y0), (x1 - t, y0)))):
                out.append((f"edge{i}", im, *at, round(.62 + .3 * math.sin(now * 1.85), 1)))
        pill, stop = glow.pod(role, (role,), (role,) if self.thinks else (), self.say or "…", int(now * 12) % 12 if self.thinks else -1, u, int(self.w * .62), False, False)
        px, py = int((self.w - pill.width) / 2), int(self.low - pill.height + u * .6)
        self.stop = (px + stop[0], py + stop[1], px + stop[2], py + stop[3])
        if self.plan:
            s = glow.steps(self.plan, u, int(self.w * .8))
            out.append(("steps", s, int((self.w - s.width) / 2), int(py - s.height + u * 2.4), 1.0))
        out.append(("pill", pill, px, py, 1.0))
        im, tip = glow.pointer(role, u)
        x, y = self.p[0] - tip[0], self.p[1] - tip[1] + (0 if self.moving else math.sin(now * 1.7) * u * .22)
        b = self.sparks.box(now)
        if b:
            b = (min(b[0], int(x)), min(b[1], int(y)), max(b[2], int(x) + im.width + 1), max(b[3], int(y) + im.height + 1))
            big = glow.Image.new("RGBA", (b[2] - b[0], b[3] - b[1]))
            self.sparks.draw(big, b[0], b[1], role, now)
            big.alpha_composite(im, (int(x) - b[0], int(y) - b[1]))
            out.append(("pointer", big, b[0], b[1], 1.0))
            self.moving = True
        else:
            out.append(("pointer", im, int(x), int(y), 1.0))
        if self.tip:
            g = glow.bubble(f"{glow.ROLE[role][2]}: {self.tip}", role, u)
            right = self.p[0] + u * 2.2 + g.width < self.w
            out.append(("bubble", g, int(max(0, self.p[0] + u * 2.2 if right else self.p[0] - g.width - u * .4)), int(min(max(0, self.p[1] - g.height * .75), self.h - g.height)), 1.0))
        row = glow.keys_row(self.keys, now, u)
        if row:
            out.append(("keys", row, int(self.p[0] + u * 3.4), int(self.p[1] + u * .4), 1.0))
            self.moving = True
        return out


LAYERS = ("edge0", "edge1", "edge2", "edge3", "steps", "pill", "pointer", "bubble", "keys")
