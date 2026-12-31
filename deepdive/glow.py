"""The pictures of what the user sees while DeepDive works: glowing pointers, speech bubbles, the pill with the stop button. Pure drawing with Pillow, no window code."""
from __future__ import annotations

import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROLE = {"boss": ((255, 197, 102), "감", "감독"), "play": ((84, 240, 207), "플", "플레이어")}
ENGLISH = {"boss": ("L", "Leader"), "play": ("P", "Player")}
WORDS = {"stop": "멈춤", "thinks": " 생각 중", "writes": "쓰는 중: "}
INK, FOAM, MIST, POD = (4, 32, 43), (234, 252, 248), (159, 201, 204), (5, 38, 50)
PINK = (255, 134, 168)


@lru_cache(64)
def font(px: int, bold: bool = True):
    for f in (["malgunbd.ttf" if bold else "malgun.ttf", "segoeuib.ttf", "NotoSansKR-Bold.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"]):
        try:
            return ImageFont.truetype(f, px)
        except OSError:
            continue
    return ImageFont.load_default()


def mix(a, b, t):
    return tuple(int(a[i] * (1 - t) + b[i] * t) for i in range(3))


def width(s: str, f) -> int:
    return int(f.getlength(s))


def cut(s: str, f, w: int) -> str:
    head, pen, tail = " ".join(s.split()).partition("✎")
    s = head + WORDS["writes"] + tail.lstrip() if pen else head
    if width(s, f) <= w:
        return s
    if pen:
        head, tail = head + WORDS["writes"] + "…", tail.lstrip(" …")
        while tail and width(head + tail, f) > w:
            tail = tail[1:]
        return head + tail.lstrip()
    while s and width(s + "…", f) > w:
        s = s[:-1]
    return s.rstrip() + "…"


def glow_of(shape: Image.Image, color, r: float, k: float) -> Image.Image:
    """Light around a shape."""
    a = shape.split()[3].filter(ImageFilter.GaussianBlur(r)).point(lambda v: min(255, int(v * k)))
    out = Image.new("RGBA", shape.size, color + (0,))
    out.putalpha(a)
    return out


def capsule(w: int, h: int, pad: int, fill, glow, k: float = 1.0, line=(234, 252, 248, 38)) -> Image.Image:
    q = 2
    im = Image.new("RGBA", ((w + 2 * pad) * q, (h + 2 * pad) * q))
    ImageDraw.Draw(im).rounded_rectangle([pad * q, pad * q, (pad + w) * q - 1, (pad + h) * q - 1], h * q // 2, fill=fill, outline=line, width=q)
    im = im.resize((w + 2 * pad, h + 2 * pad), Image.LANCZOS)
    out = glow_of(im, glow, pad * .5, k)
    out.alpha_composite(im)
    return out


@lru_cache(64)
def orb(role: str, d: int, on: bool, phase: int) -> Image.Image:
    """The light of one role. phase >= 0: it is thinking."""
    c, ch, _ = ROLE[role]
    q, p = 3, max(6, d // 3)
    n = (d + 2 * p) * q
    im = Image.new("RGBA", (n, n))
    g = ImageDraw.Draw(im)
    a, b = p * q, (p + d) * q
    if on:
        for i in range(24, 0, -1):
            t = i / 24
            col = mix((255, 255, 255), c, min(1, t * 1.7)) if t < .6 else mix(c, (0, 0, 0), (t - .6) * .55)
            r = (b - a) / 2 * t
            cx, cy = a + (b - a) * (.38 + .12 * t), a + (b - a) * (.32 + .18 * t)
            g.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col + (255,))
        m = Image.new("L", (n, n))
        ImageDraw.Draw(m).ellipse([a, a, b, b], fill=255)
        im.putalpha(ImageChops.multiply(im.split()[3], m))
    else:
        g.ellipse([a, a, b, b], fill=c + (38,))
    g = ImageDraw.Draw(im)
    if phase >= 0:
        s = phase * 30
        for i in range(18):
            g.arc([a - p * q * .55, a - p * q * .55, b + p * q * .55, b + p * q * .55], s + i * 9, s + i * 9 + 10, fill=c + (int(15 + i * 13),), width=max(3, int(d * q * .075)))
    g.text(((a + b) / 2, (a + b) / 2 + q), ch, font=font(int(d * q * .5)), fill=(INK if on else mix(c, (255, 255, 255), .3)) + (255 if on else 150,), anchor="mm")
    im = im.resize((d + 2 * p, d + 2 * p), Image.LANCZOS)
    if on:
        out = glow_of(im, c, p * .6, .9)
        out.alpha_composite(im)
        return out
    return im


@lru_cache(160)
def pod(now: str, on: tuple, think: tuple, say: str, phase: int, u: float, maxw: int, paused: bool, mini: bool, button: bool = True):
    """The pill: who works, what is being done, stop. (picture, place of the stop button)"""
    c = ROLE[now][0]
    d, h, pad = int(u * 2.9), int(u * (3.2 if mini else 4.4)), int(u * 2)
    f1, f2, f3 = font(int(u * 1.15)), font(int(u * (1.35 if mini else 1.6))), font(int(u * 1.35))
    roles = [r for r in ROLE if r in on] or [now] if mini else list(ROLE)
    crew = int(len(roles) * d + (len(roles) - 1) * u * .55)
    stop = WORDS["stop"]
    sw = width(stop, f3) + int(u * 2.6) if button else 0
    room = maxw - crew - sw - int(u * 5)
    line, who = cut(say, f2, room), ROLE[now][2] + (WORDS["thinks"] if now in think else "")
    tw = max(width(line, f2), 0 if mini else width(who, f1))
    w = int(u * 1.1 + crew + u * 1.1 + tw + u * 1.3 + sw + u * .7)
    im = capsule(w, h, pad, POD + (238,), c, .85)
    x, cy = pad + int(u * 1.1), pad + h // 2
    for r in roles:
        o = orb(r, d, r in on, phase if r in think else -1)
        im.alpha_composite(o, (x + d // 2 - o.width // 2, cy - o.height // 2))
        x += int(d + u * .55)
    x += int(u * .55)
    g = ImageDraw.Draw(im)
    if mini:
        g.text((x, cy), line, font=f2, fill=FOAM, anchor="lm")
    else:
        g.text((x, cy - u * .92), who, font=f1, fill=mix(c, (255, 255, 255), .15), anchor="lm")
        g.text((x, cy + u * .78), line, font=f2, fill=FOAM, anchor="lm")
    if not button:
        return im, None
    x += int(tw + u * 1.3)
    sh = int(u * 2.9) if not mini else int(u * 2.4)
    b = capsule(sw, sh, int(u * .8), (255, 134, 162, 255) if not paused else (84, 240, 207, 255), (255, 111, 149), .5, (255, 255, 255, 110))
    im.alpha_composite(b, (x - int(u * .8), cy - b.height // 2))
    ImageDraw.Draw(im).text((x + sw / 2, cy), stop, font=f3, fill=(58, 5, 20) if not paused else INK, anchor="mm")
    return im, (x, cy - sh // 2, x + sw, cy + sh // 2)


@lru_cache(80)
def steps(plan: tuple, u: float, maxw: int) -> Image.Image:
    """This step and the next ones."""
    f, h, pad, gap, W = font(int(u * 1.2)), int(u * 2.35), int(u * 1.1), int(u * .55), []
    tot = 0
    for i, s in enumerate(plan[:4]):
        s = cut(s, f, int(u * 17))
        w = width(s, f) + int(u * 1.9)
        if tot + w > maxw:
            break
        W.append((s, w))
        tot += w + gap
    im = Image.new("RGBA", (max(1, tot - gap) + 2 * pad, h + 2 * pad))
    x = 0
    for i, (s, w) in enumerate(W):
        b = capsule(w, h, pad, FOAM + (250,) if not i else POD + (214,), ROLE["play"][0] if not i else (0, 0, 0), .8 if not i else .3, (234, 252, 248, 34))
        t = Image.new("RGBA", im.size)
        t.paste(b, (x, 0))
        im = Image.alpha_composite(im, t)
        ImageDraw.Draw(im).text((x + pad + w / 2, pad + h / 2), s, font=f, fill=INK if not i else MIST, anchor="mm")
        x += w + gap
    return im


@lru_cache(8)
def pointer(role: str, u: float):
    """The glowing pointer. (picture, place of its tip)"""
    c, q, s = ROLE[role][0], 4, u * 3.4 / 32
    pad = int(u * 2.2)
    n = (int(u * 3.4) + 2 * pad) * q
    pt = lambda x, y: ((x * s + pad) * q, (y * s + pad) * q)  # noqa: E731
    P = [pt(*p) for p in ((3, 1.6), (4.6, 1.2), (27.2, 11.8), (28.4, 13.2), (27, 14.3), (18.1, 16.9), (16.2, 18.6), (12.6, 27.3), (11.3, 28.3), (10.1, 27.2), (3, 2.6))]
    m = Image.new("L", (n, n))
    ImageDraw.Draw(m).polygon(P, fill=255)
    m = m.filter(ImageFilter.GaussianBlur(q * .9)).point(lambda v: 255 if v > 120 else int(v * 2))
    body = Image.new("RGBA", (n, n))
    g = ImageDraw.Draw(body)
    for i in range(40, 0, -1):
        t = i / 40
        x, y = pt(11, 8)
        r = u * 3.2 * q * t
        g.ellipse([x - r, y - r, x + r, y + r], fill=(mix((255, 255, 255), c, min(1, t * 1.9)) if t < .55 else mix(c, POD, (t - .55) * 1.7)) + (255,))
    body.putalpha(m)
    rim = Image.new("RGBA", (n, n), (255, 255, 255, 0))
    rim.putalpha(ImageChops.subtract(m.filter(ImageFilter.MaxFilter(5)), m.filter(ImageFilter.MinFilter(5))))
    body.alpha_composite(rim)
    im = body.resize((n // q, n // q), Image.LANCZOS)
    out = glow_of(im, c, u * .9, 1.5)
    out.alpha_composite(glow_of(im, c, u * .32, 1.0))
    out.alpha_composite(im)
    return out, (pad + 3 * s, pad + 1.6 * s)


@lru_cache(64)
def cap(text: str, u: float) -> Image.Image:
    f, h, pad = font(int(u * 1.4)), int(u * 2.6), int(u * .9)
    w = max(h, width(text, f) + int(u * 1.3))
    im = Image.new("RGBA", (w + 2 * pad, h + 2 * pad + int(u * .3)))
    g = ImageDraw.Draw(im)
    g.rounded_rectangle([pad, pad + u * .32, pad + w, pad + h + u * .32], u * .6, fill=(217, 88, 125, 255))
    g.rounded_rectangle([pad, pad, pad + w, pad + h], u * .6, fill=(255, 232, 239, 255))
    out = glow_of(im, PINK, u * .45, .9)
    out.alpha_composite(im)
    ImageDraw.Draw(out).text((pad + w / 2, pad + h / 2), text, font=f, fill=INK, anchor="mm")
    return out


def keys_row(keys: list, now: float, u: float):
    """Keys just pressed pop up and fade. keys: [(text, start)]"""
    live = [(cap(k, u), now - t) for k, t in keys if 0 <= now - t < 2.6]
    if not live:
        return None
    up = int(u * 2)
    im = Image.new("RGBA", (sum(c.width for c, _ in live) - int(u * 1.4) * (len(live) - 1), max(c.height for c, _ in live) + 2 * up))
    x = 0
    for c, a in live:
        y = up + int(u * 1.2 * (1 - a / .16) if a < .16 else -u * 1.6 * max(0, a - 2.25) / .35)
        o = min(1, a / .1) * (1 if a < 2.25 else max(0, 1 - (a - 2.25) / .35))
        if o < 1:
            c = c.copy()
            c.putalpha(c.split()[3].point(lambda v: int(v * o)))  # noqa: B023
        t = Image.new("RGBA", im.size)
        t.paste(c, (x, max(0, y)))
        im = Image.alpha_composite(im, t)
        x += c.width - int(u * 1.4)
    return im


@lru_cache(64)
def bubble(text: str, role: str, u: float) -> Image.Image:
    """The bubble beside the pointer."""
    return tag(cut(text, font(int(u * 1.25)), int(u * 34)), role, u)


def tag(text: str, role: str, u: float) -> Image.Image:
    f = font(int(u * 1.25))
    w, h, pad = width(text, f) + int(u * 1.7), int(u * 2.1), int(u * .7)
    im = capsule(w, h, pad, mix(ROLE[role][0], (255, 255, 255), .2) + (255,), ROLE[role][0], .6, (255, 255, 255, 80))
    ImageDraw.Draw(im).text((pad + w / 2, pad + h / 2), text, font=f, fill=INK, anchor="mm")
    return im


@lru_cache(16)
def edge(role: str, w: int, h: int, u: float):
    """The light along the edges: top, bottom, left, right."""
    c, t = ROLE[role][0], int(u * 2.6)
    ramp = Image.new("L", (1, t))
    for y in range(t):
        ramp.putpixel((0, y), int(165 * (1 - y / t) ** 2.2) if y > 2 else 215)
    top = Image.new("RGBA", (w, t), c + (0,))
    top.putalpha(ramp.resize((w, t)))
    left = Image.new("RGBA", (t, h), c + (0,))
    left.putalpha(ramp.rotate(90, expand=True).resize((t, h)))
    return top, top.transpose(Image.FLIP_TOP_BOTTOM), left, left.transpose(Image.FLIP_LEFT_RIGHT)


class Sparks:
    """Sparks behind the pointer and rings where it presses."""

    def __init__(self, u: float):
        self.u, self.bits, self.rings = u, [], []

    def trail(self, x, y, now):
        for _ in range(2):
            self.bits.append([x, y, random.uniform(-40, 40), random.uniform(-55, -5), random.uniform(.12, .36) * self.u, now])

    def ring(self, x, y, now, k=1.0):
        self.rings.append((x, y, now, k))

    def box(self, now):
        self.bits = [b for b in self.bits if now - b[5] < .85][-90:]
        self.rings = [r for r in self.rings if now - r[2] < .7]
        p = [(b[0] + b[2] * (now - b[5]), b[1] + b[3] * (now - b[5]), b[4] * 4) for b in self.bits] + [(r[0], r[1], self.u * 4.6 * r[3]) for r in self.rings]
        return p and (int(min(x - r for x, _, r in p)) - 2, int(min(y - r for _, y, r in p)) - 2, int(max(x + r for x, _, r in p)) + 2, int(max(y + r for _, y, r in p)) + 2)

    def draw(self, im: Image.Image, ox: int, oy: int, role: str, now: float):
        g, c = ImageDraw.Draw(im, "RGBA"), ROLE[role][0]
        for x, y, vx, vy, r, t in self.bits:
            a = max(0.0, now - t)
            x, y, k = x + vx * a - ox, y + vy * a - oy, 1 - a / .85
            for m, o in ((3.2, 34), (1.7, 70), (1, 230)):
                g.ellipse([x - r * m * k, y - r * m * k, x + r * m * k, y + r * m * k], fill=mix(c, (255, 255, 255), .5 if m == 1 else 0) + (int(o * k),))
        for x, y, t, k in self.rings:
            v = min(1.0, max(0.0, (now - t) / .7))
            for s in (1, .6):
                r = self.u * 4.2 * k * v * s + 1
                g.ellipse([x - ox - r, y - oy - r, x - ox + r, y - oy + r], outline=c + (int(255 * (1 - v) ** 2),), width=max(2, int(self.u * .3 * (1 - v))))


def language(lang: str) -> None:
    if lang == "en":
        for k, (a, b) in ENGLISH.items():
            ROLE[k] = (ROLE[k][0], a, b)
        WORDS.update(stop="Stop", thinks=" is thinking", writes="writing: ")
