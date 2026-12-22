"""Q다이브 동반자 그림 (PIL). Freefall(MIT) 의 Drop 동반자를 그대로 옮김:
app/Sources/FreefallClient/UI/{Theme,BuddyViews,Flight,Overlay}.swift 의 모양·색·크기·시간 값.
윈도우와 상관없는 순수 그림 코드라 리눅스에서도 그려 볼 수 있다(overlay.py 가 화면에 올림).

단위: pt (Freefall 값 그대로). 화면 화소 = pt × S.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SS = 4  # 매끈하게 그리려고 크게 그린 뒤 줄임


def hx(v: int, a: float = 1.0) -> tuple[int, int, int, int]:
    return (v >> 16) & 255, (v >> 8) & 255, v & 255, int(round(255 * a))


# Theme.Palette (light, dark)
PAL = {
    "canopy": (0xFF6233, 0xFF7246), "canopyHi": (0xFF8F61, 0xFF9C73), "canopyDeep": (0xE34A1C, 0xF0582B),
    "sky": (0x5E9BFF, 0x7EAFFF), "hold": (0xF2A600, 0xFFBB2E), "holdDeep": (0xD48A00, 0xE8A010),
    "cutaway": (0xE3365A, 0xFF5577), "landed": (0x1FA971, 0x38C98B),
    "ink": (0x15171C, 0xF3F4F7), "ink2": (0x5A606C, 0xA4A9B5),
    "surface": (0xFFFFFF, 0x1D1F26),
}


# Q다이브 몸 색 (기본 색만 바꿈; 멈춤·오류·끝 색은 뜻이 있어 그대로). QDIVE_THEME 로 고름.
THEMES = {
    "freefall": {"canopy": (0xFF6233, 0xFF7246), "canopyHi": (0xFF8F61, 0xFF9C73), "canopyDeep": (0xE34A1C, 0xF0582B), "sky": (0x5E9BFF, 0x7EAFFF)},
    "cobalt": {"canopy": (0x2F6BFF, 0x4C82FF), "canopyHi": (0x6E9BFF, 0x86ACFF), "canopyDeep": (0x1846D6, 0x2A5AE8), "sky": (0xB8E3FF, 0xCDEBFF)},
    "violet": {"canopy": (0x7B5CFF, 0x8E74FF), "canopyHi": (0xA592FF, 0xB3A3FF), "canopyDeep": (0x5536E0, 0x6447F0), "sky": (0xFFD1F2, 0xFFDDF6)},
    # 보라 → 청록 (네이버 버드 소개 그림의 색감만 참고, 모양·로고는 우리 것)
    "aurora": {"canopy": (0x5B7BFF, 0x6C8AFF), "canopyHi": (0x9466FF, 0xA37BFF), "canopyDeep": (0x14C2B4, 0x2AD4C6), "sky": (0xE4FFFB, 0xEFFFFD)},
    "teal": {"canopy": (0x10B3A3, 0x22C7B6), "canopyHi": (0x4FD6C6, 0x66E0D2), "canopyDeep": (0x08877C, 0x0F9C8F), "sky": (0xD9FFF8, 0xE6FFFA)},
}
PAL.update(THEMES.get(os.environ.get("QDIVE_THEME", "aurora"), THEMES["aurora"]))


def set_theme(name: str) -> None:
    PAL.update(THEMES[name])
    body_gradient.cache_clear()


def col(name: str, dark: bool, a: float = 1.0):
    return hx(PAL[name][1 if dark else 0], a)


# ---- Theme.Buddy ----
BUDDY = 28.0
TIP = (3.0, 3.0)
TIP_TO_CENTER = (13.0, 13.0)
REST_OFFSET = (24.0, 20.0)
BREATH_PERIOD = 3.6
TRAIL_SAMPLES = 12
TRAIL_STEP = 0.022
MAX_TILT = 40.0
PILL_GAP = 22.0

STATE_WORD_KO = {"idle": "", "listening": "듣는 중", "thinking": "생각 중", "working": "하는 중",
                 "waiting": "기다리는 중", "paused": "멈춤", "error": "오류", "done": "끝"}


def flight_duration(d_px: float, S: float) -> float:
    d = d_px / S
    return min(max(d / 900, 0.55), 1.2)


def arc_lift(d: float) -> float:
    return min(d * 0.22, 110)


# ---- Flight (Flight.swift) ----
class Flight:
    def __init__(self, s, t, start_time, S):
        self.s, self.t, self.t0 = s, t, start_time
        dx, dy = t[0] - s[0], t[1] - s[1]
        d = max(0.001, math.hypot(dx, dy))
        mid = ((s[0] + t[0]) / 2, (s[1] + t[1]) / 2)
        n = (-dy / d, dx / d)
        if n[1] > 0 or (n[1] == 0 and n[0] > 0):
            n = (-n[0], -n[1])
        lift = arc_lift(d / S) * S
        self.c = (mid[0] + n[0] * lift, mid[1] + n[1] * lift)
        self.dur = flight_duration(d, S)

    @staticmethod
    def ease(u):
        return 4 * u * u * u if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2

    def progress(self, now):
        return min(max((now - self.t0) / self.dur, 0.0), 1.0)

    def finished(self, now):
        return now >= self.t0 + self.dur

    def point(self, e):
        a, b, c = (1 - e) ** 2, 2 * (1 - e) * e, e * e
        return (a * self.s[0] + b * self.c[0] + c * self.t[0], a * self.s[1] + b * self.c[1] + c * self.t[1])

    def tangent(self, e):
        return (2 * (1 - e) * (self.c[0] - self.s[0]) + 2 * e * (self.t[0] - self.c[0]),
                2 * (1 - e) * (self.c[1] - self.s[1]) + 2 * e * (self.t[1] - self.c[1]))

    def pose(self, now):
        u = self.progress(now)
        e = self.ease(u)
        tx, ty = self.tangent(e)
        ang = math.degrees(math.atan2(ty, tx)) + 135
        while ang > 180:
            ang -= 360
        while ang < -180:
            ang += 360
        w = math.sin(math.pi * u)
        tilt = max(-MAX_TILT, min(MAX_TILT, ang * w))
        return self.point(e), tilt, 1 + 0.12 * w

    def trail(self, now):
        if self.finished(now):
            return []
        out = []
        for i in range(1, TRAIL_SAMPLES + 1):
            t = now - i * TRAIL_STEP
            if t <= self.t0:
                break
            k = (i - 1) / (TRAIL_SAMPLES - 1)
            out.append((self.point(self.ease(self.progress(t))), 7 - 6 * k, 0.45 * (1 - k)))
        return out


# ---- 글꼴 ----
FONT_FILES = {
    "regular": ["malgun.ttf", "C:/Windows/Fonts/malgun.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"],
    "bold": ["malgunbd.ttf", "C:/Windows/Fonts/malgunbd.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"],
}


@lru_cache(maxsize=64)
def font(weight: str, px: int):
    for f in FONT_FILES[weight]:
        try:
            if f.endswith(".ttc"):
                return ImageFont.truetype(f, px, index=1)  # KR
            return ImageFont.truetype(f, px)
        except OSError:
            continue
    return ImageFont.load_default()


# ---- Drop 모양 (BuddyViews.DropShape) ----
def drop_points(k: float, ox: float = 0, oy: float = 0, steps: int = 48):
    """28pt 상자 기준 점들 × k. 끝(3,3)에서 원(중심 16,16 반지름 9)에 접하는 선."""
    pts = [(ox + 3 * k, oy + 3 * k), (ox + 18.43 * k, oy + 7.34 * k)]
    a0 = math.atan2(7.34 - 16, 18.43 - 16)
    a1 = math.atan2(18.43 - 16, 7.34 - 16)
    if a1 < a0:
        a1 += 2 * math.pi
    for i in range(1, steps + 1):
        a = a0 + (a1 - a0) * i / steps
        pts.append((ox + (16 + 9 * math.cos(a)) * k, oy + (16 + 9 * math.sin(a)) * k))
    return pts


def gradient(size, colors, angle_tl_br=True):
    """왼쪽 위 → 오른쪽 아래 선형 그라데이션 (색 여러 개)."""
    w, h = size
    g = Image.new("RGBA", (w, h))
    px = g.load()
    n = len(colors) - 1
    for y in range(h):
        for x in range(w):
            f = (x / max(1, w - 1) + y / max(1, h - 1)) / 2
            i = min(n - 1, int(f * n))
            lf = f * n - i
            a, b = colors[i], colors[i + 1]
            px[x, y] = tuple(int(a[j] + (b[j] - a[j]) * lf) for j in range(4))
    return g


@lru_cache(maxsize=32)
def body_gradient(state: str, dark: bool, px: int):
    if state in ("waiting", "paused"):
        cs = [col("hold", dark, 0.85), col("hold", dark), col("holdDeep", dark)]
    elif state == "error":
        cs = [col("cutaway", dark, 0.85), col("cutaway", dark), col("cutaway", dark)]
    else:
        cs = [col("canopyHi", dark), col("canopy", dark), col("canopyDeep", dark)]
    return gradient((px, px), cs)


def glow_of(state: str, dark: bool):
    if state in ("waiting", "paused"):
        return col("hold", dark, 0.45), 7, 4
    if state == "error":
        return col("cutaway", dark, 0.4), 6, 4
    if state == "working":
        return col("canopy", dark, 0.55), 10, 6
    return col("canopy", dark, 0.40), 6, 4


def ring(d: ImageDraw.ImageDraw, cx, cy, r, color, width):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=max(1, int(round(width))))


def buddy(state: str, *, S: float = 1.5, dark: bool = False, now: float = 0.0, mic: float = 0.0,
          breath: float = 0.0, burst: float | None = None, scale: float = 1.0, tilt: float = 0.0,
          squish: float = 1.0, squish_angle: float = 0.0, jelly: bool = True):
    """동반자 한 장 (RGBA) 과 그 안에서 끝(tip)의 위치. 고리·빛 번짐을 위해 둘레를 넉넉히 둔다.
    squish: squish_angle(도, 화면 기준) 방향으로 늘어남(>1) / 찌그러짐(<1). 넓이는 그대로(말랑한 느낌).
    jelly: 젤리처럼 속이 비치는 빛과 그늘."""
    box = 96.0  # pt
    k = S * SS
    W = int(box * k)
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    # 28pt 상자를 가운데에: 몸 중심(16,16)이 그림 가운데
    ox = W / 2 - 16 * k
    oy = W / 2 - 16 * k
    cx, cy = W / 2, W / 2
    d = ImageDraw.Draw(img)
    # 듣는 중 고리
    if state == "listening":
        r = 11 * k * (1 + mic * 0.9)
        ring(d, cx, cy, r, col("canopy", dark, 0.55), 1.6 * k)
        r2 = 11 * k * (1.3 + mic * 1.3)
        ring(d, cx, cy, r2, col("canopy", dark, 0.22), 1.2 * k)
    # 끝 표시 퍼짐
    if burst is not None and burst < 0.6:
        r = 11 * k * (0.6 + 1.6 * (burst / 0.6))
        ring(d, cx, cy, r, col("landed", dark, 0.5 * (1 - burst / 0.6)), 2 * k)
    # 몸: 숨쉬기·비행 크기·기울기
    sc = scale * (1 + 0.035 * breath)
    body = Image.new("RGBA", (int(BUDDY * k), int(BUDDY * k)), (0, 0, 0, 0))
    mask = Image.new("L", body.size, 0)
    ImageDraw.Draw(mask).polygon(drop_points(k), fill=255)
    fill = body_gradient(state, dark, body.size[0])
    body.paste(fill, (0, 0), mask)
    bd = ImageDraw.Draw(body)
    if state == "thinking":  # 빛 띠가 115도로 1.1초마다 지나감
        ph = (now % 1.1) / 1.1
        band = Image.new("RGBA", (int(14 * k), int(48 * k)), (0, 0, 0, 0))
        bw = band.size[0]
        bdraw = ImageDraw.Draw(band)
        stops = [(0, (255, 255, 255, 0)), (0.33, (255, 255, 255, 204)), (0.66, col("sky", dark, 0.5)), (1, (255, 255, 255, 0))]
        for x in range(bw):
            f = x / max(1, bw - 1)
            for i in range(3):
                if stops[i][0] <= f <= stops[i + 1][0]:
                    a, b = stops[i][1], stops[i + 1][1]
                    lf = (f - stops[i][0]) / (stops[i + 1][0] - stops[i][0])
                    c = tuple(int(a[j] + (b[j] - a[j]) * lf) for j in range(4))
                    bdraw.line([(x, 0), (x, band.size[1])], fill=c)
                    break
        band = band.rotate(-25, expand=True, resample=Image.BICUBIC)
        layer = Image.new("RGBA", body.size, (0, 0, 0, 0))
        bx = int((14 + (-24 + 48 * ph)) * k - band.size[0] / 2)
        by = int(14 * k - band.size[1] / 2)
        layer.alpha_composite(band, (max(-band.size[0], min(body.size[0], bx)), by)) if -band.size[0] < bx < body.size[0] else None
        clip = Image.new("RGBA", body.size, (0, 0, 0, 0))
        clip.paste(layer, (0, 0), mask)
        body.alpha_composite(clip)
    if jelly:  # 젤리: 오른쪽 아래 속 그늘 + 왼쪽 위 부드러운 빛 + 가장자리 안쪽 빛
        gel = Image.new("RGBA", body.size, (0, 0, 0, 0))
        g1 = Image.new("L", body.size, 0)
        ImageDraw.Draw(g1).ellipse([18 * k, 18 * k, 30 * k, 30 * k], fill=150)
        g1 = g1.filter(ImageFilter.GaussianBlur(3.2 * k))
        gel.paste(Image.new("RGBA", body.size, col("canopyDeep", dark)[:3] + (255,)), (0, 0), g1)
        g2 = Image.new("L", body.size, 0)
        ImageDraw.Draw(g2).ellipse([6 * k, 6 * k, 17 * k, 16 * k], fill=110)
        g2 = g2.filter(ImageFilter.GaussianBlur(2.6 * k))
        gel.paste(Image.new("RGBA", body.size, (255, 255, 255, 255)), (0, 0), g2)
        rim = mask.filter(ImageFilter.GaussianBlur(1.6 * k))
        rim = Image.eval(Image.composite(Image.new("L", body.size, 0), Image.eval(rim, lambda v: 255 - v), Image.new("L", body.size, 255)),
                         lambda v: min(255, v * 2) // 3)
        gel.paste(Image.new("RGBA", body.size, (255, 255, 255, 255)), (0, 0), Image.composite(rim, Image.new("L", body.size, 0), mask))
        clip = Image.new("RGBA", body.size, (0, 0, 0, 0))
        clip.paste(gel, (0, 0), mask)
        body.alpha_composite(clip)
    # 밝은 반사 (9x6, -45도, 12.5,12.5)
    hl = Image.new("RGBA", (int(9 * k), int(6 * k)), (0, 0, 0, 0))
    ImageDraw.Draw(hl).ellipse([0, 0, hl.size[0] - 1, hl.size[1] - 1], fill=(255, 255, 255, 89 if not jelly else 120))
    if jelly:
        hl = hl.filter(ImageFilter.GaussianBlur(0.35 * k))
    hl = hl.rotate(45, expand=True, resample=Image.BICUBIC)
    body.alpha_composite(hl, (int(12.5 * k - hl.size[0] / 2), int(12.5 * k - hl.size[1] / 2)))
    # 흰 테두리 1.6pt
    pts = drop_points(k)
    bd.line(pts + [pts[0]], fill=(255, 255, 255, 242), width=int(1.6 * k), joint="curve")
    # 가운데 기호
    gc = (16 * k, 16 * k)
    if state in ("paused", "waiting"):
        for dx in (-2.2, 2.2):
            x = gc[0] + dx * k / 1.0 - 1.1 * k + (0 if dx < 0 else 0)
            bd.rounded_rectangle([gc[0] + (dx - 1.1) * k, gc[1] - 3.5 * k, gc[0] + (dx + 1.1) * k, gc[1] + 3.5 * k],
                                 radius=0.8 * k, fill="white")
    elif state == "error":
        f = font("bold", int(10 * k))
        bd.text(gc, "!", font=f, fill="white", anchor="mm")
    elif state == "done":
        w = 1.4 * k
        bd.line([(gc[0] - 3.2 * k, gc[1] + 0.2 * k), (gc[0] - 0.9 * k, gc[1] + 2.5 * k), (gc[0] + 3.4 * k, gc[1] - 2.6 * k)],
                fill="white", width=int(w), joint="curve")
    if sc != 1.0 or tilt or abs(squish - 1.0) > 0.005:
        big = int(BUDDY * k * 1.6)
        canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        canvas.alpha_composite(body, (int(big / 2 - 16 * k), int(big / 2 - 16 * k)))
        if sc != 1.0:
            ns = int(big * sc)
            canvas = canvas.resize((ns, ns), Image.BICUBIC)
            big = ns
        if abs(squish - 1.0) > 0.005:  # 움직이는 쪽으로 늘이고 옆으로 좁힘 (넓이 같게)
            r1 = canvas.rotate(squish_angle, resample=Image.BICUBIC)
            w2, h2 = int(big * squish), int(big / squish)
            r1 = r1.resize((w2, h2), Image.BICUBIC)
            nb = max(w2, h2, big)
            pad_ = Image.new("RGBA", (nb, nb), (0, 0, 0, 0))
            pad_.alpha_composite(r1, ((nb - w2) // 2, (nb - h2) // 2))
            canvas = pad_.rotate(-squish_angle, resample=Image.BICUBIC)
            big = nb
        if tilt:
            canvas = canvas.rotate(-tilt, resample=Image.BICUBIC)
        place = (int(cx - big / 2), int(cy - big / 2 - 1.5 * breath * k))
    else:
        canvas = body
        place = (int(ox), int(oy - 1.5 * breath * k))
    # 빛 번짐 (그림자): 몸 모양을 번지게 해서 아래로
    gcol, grad, gy = glow_of(state, dark)
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sh_mask = Image.new("L", img.size, 0)
    sh_mask.paste(canvas.split()[3], (place[0], place[1] + int(gy * k)))
    sh_mask = sh_mask.filter(ImageFilter.GaussianBlur(grad * k / 2))
    sh.paste(Image.new("RGBA", img.size, gcol[:3] + (255,)), (0, 0), sh_mask.point(lambda v: v * gcol[3] // 255))
    img.alpha_composite(sh)
    img.alpha_composite(canvas, place)
    out = img.resize((int(box * S), int(box * S)), Image.LANCZOS)
    # 끝(tip) 위치 (그림 안, 화면 화소): 몸 중심에서 (-13,-13)pt, 기울기는 무시(Freefall 도 끝 = 목표점)
    tip = (out.size[0] / 2 - 13 * S, out.size[1] / 2 - 13 * S)
    return out, tip


# ---- 바탕 (FloatingSurface) ----
def surface(size, radius, dark: bool, shape=None, alpha: float = 0.94):
    """둥근 바탕 + 가는 테두리 + 그림자. size 는 화소(이미 S 곱함)."""
    w, h = size
    pad = 14
    img = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    m = Image.new("L", img.size, 0)
    md = ImageDraw.Draw(m)
    if shape is None:
        md.rounded_rectangle([pad, pad, pad + w, pad + h], radius=radius, fill=255)
    else:
        shape(md, pad)
    sh = m.filter(ImageFilter.GaussianBlur(6))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    shadow.paste(Image.new("RGBA", img.size, (0, 0, 0, 255)), (0, 5), sh.point(lambda v: v * 46 // 255))
    img.alpha_composite(shadow)
    face = Image.new("RGBA", img.size, col("surface", dark, alpha))
    img.paste(face, (0, 0), m)
    edge = m.filter(ImageFilter.FIND_EDGES)
    line = Image.new("RGBA", img.size, (21, 23, 28, 41) if not dark else (255, 255, 255, 30))
    img.paste(line, (0, 0), edge.point(lambda v: 255 if v > 40 else 0))
    return img, pad


def state_dot(state: str, dark: bool):
    if state in ("waiting", "paused"):
        return col("hold", dark)
    if state == "error":
        return col("cutaway", dark)
    if state == "done":
        return col("landed", dark)
    return col("canopy", dark)


def label_pill(state: str, text: str, *, S: float = 1.5, dark: bool = False, now: float = 0.0):
    """상태 알약: 점 + 글 + 멈춤 단추. (그림, {'stop': 사각형})"""
    f = font("bold", int(12 * S))
    tw = int(f.getlength(text))
    h = int(26 * S)
    w = int(10 * S + 6 * S + 7 * S + tw + 7 * S + 18 * S + 4 * S)
    img, pad = surface((w, h), h // 2, dark)
    d = ImageDraw.Draw(img)
    x = pad + 10 * S
    cy = pad + h / 2
    dot = state_dot(state, dark)
    if state == "listening":
        dot = dot[:3] + (int(255 * (0.55 + 0.45 * math.cos(2 * math.pi * now / 1.2))),)
    r = 3 * S
    d.ellipse([x, cy - r, x + 2 * r, cy + r], fill=dot)
    x += 6 * S + 7 * S
    d.text((x, cy), text, font=f, fill=col("ink", dark), anchor="lm")
    if state == "thinking":  # 글자 위 하늘색 빛 지나감
        ph = (now % 1.1) / 1.1
        sx = int(x + tw * ph)
        glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(glow).text((x, cy), text, font=f, fill=col("sky", dark), anchor="lm")
        band = Image.new("L", img.size, 0)
        ImageDraw.Draw(band).rectangle([sx - int(tw * 0.25), 0, sx + int(tw * 0.25), img.size[1]], fill=255)
        band = band.filter(ImageFilter.GaussianBlur(tw * 0.1 + 1))
        img.paste(glow, (0, 0), Image.composite(glow.split()[3], Image.new("L", img.size, 0), band))
    x += tw + 7 * S
    bx0, by0 = x, cy - 9 * S
    d.ellipse([bx0, by0, bx0 + 18 * S, by0 + 18 * S], fill=col("ink", dark, 0.10))
    d.rounded_rectangle([bx0 + 5.5 * S, cy - 3.5 * S, bx0 + 12.5 * S, cy + 3.5 * S], radius=1.5 * S, fill=col("ink", dark))
    return img, {"stop": (int(bx0), int(by0), int(bx0 + 18 * S), int(by0 + 18 * S))}


def confirm_pill(summary: str, remaining: float, total: float, *, S: float = 1.5, dark: bool = False, hovering=False):
    """확인 알약: 남은 시간 고리 + 요약 + 'N초 후' + 취소 / 지금. (그림, {'cancel','now'})"""
    secs = int(math.ceil(max(0.0, remaining)))
    fl = font("bold", int(12 * S))
    fc = font("regular", int(12 * S))
    fm = font("bold", int(11 * S))
    after = f"{secs}초 후"
    w_sum, w_after = int(fl.getlength(summary)), int(fc.getlength(after))
    w_c, w_n = int(fl.getlength("취소") + 18 * S), int(fl.getlength("지금") + 18 * S)
    h = int(34 * S)
    w = int(6 * S + 22 * S + 8 * S + w_sum + 8 * S + w_after + 8 * S + 1 + 8 * S + w_c + 8 * S + w_n + 6 * S)
    img, pad = surface((w, h), h // 2, dark)
    d = ImageDraw.Draw(img)
    cy = pad + h / 2
    x = pad + 6 * S
    r = 11 * S
    d.ellipse([x, cy - r, x + 2 * r, cy + r], outline=col("hold", dark, 0.2) if hovering else col("ink", dark, 0.12), width=int(2.2 * S))
    frac = remaining / total if total > 0 else 0
    if frac > 0:
        d.arc([x, cy - r, x + 2 * r, cy + r], -90, -90 + 360 * frac, fill=col("hold", dark), width=int(2.2 * S))
    d.text((x + r, cy), str(secs), font=fm, fill=col("ink", dark), anchor="mm")
    x += 22 * S + 8 * S
    d.text((x, cy), summary, font=fl, fill=col("ink", dark), anchor="lm")
    x += w_sum + 8 * S
    d.text((x, cy), after, font=fc, fill=col("ink2", dark), anchor="lm")
    x += w_after + 8 * S
    d.line([(x, cy - 9 * S), (x, cy + 9 * S)], fill=(21, 23, 28, 41) if not dark else (255, 255, 255, 41), width=1)
    x += 1 + 8 * S
    c_box = (int(x), int(cy - 11 * S), int(x + w_c), int(cy + 11 * S))
    d.rounded_rectangle(c_box, radius=11 * S, fill=col("ink", dark, 0.07))
    d.text(((c_box[0] + c_box[2]) / 2, cy), "취소", font=fl, fill=col("ink", dark), anchor="mm")
    x += w_c + 8 * S
    n_box = (int(x), int(cy - 11 * S), int(x + w_n), int(cy + 11 * S))
    d.text(((n_box[0] + n_box[2]) / 2, cy), "지금", font=fl, fill=col("canopy", dark), anchor="mm")
    return img, {"cancel": c_box, "now": n_box}


def bubble_visible(text: str, age: float) -> int:
    per = min(0.022, 0.9 / max(1, len(text)))
    return min(len(text), max(0, int(age / per)))


def bubble_opacity(text: str, age: float) -> float:
    typed = min(0.9, 0.022 * len(text))
    words = len(text.split())
    fade_start = typed + 3 + 0.04 * words
    return 1.0 if age < fade_start else max(0.0, 1 - (age - fade_start) / 0.40)


def _wrap(text, f, maxw):
    lines, cur = [], ""
    for ch in text:
        if ch == "\n" or f.getlength(cur + ch) > maxw:
            lines.append(cur)
            cur = "" if ch in "\n " else ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines[:4]


def speech_bubble(text: str, style: str, age: float, *, tail_left: bool = True, S: float = 1.5, dark: bool = False):
    """말풍선. style: 'say'(Q다이브가 하는 말, 한 글자씩) / 'transcript'(내가 한 말, 깜빡이는 커서). (그림, 불투명도)"""
    f = font("regular", int(13.5 * S))
    shown = text[: bubble_visible(text, age)] if style == "say" else text
    maxw = int((240 - 24) * S)
    lines = _wrap(text, f, maxw) or [""]
    full_w = max(int(f.getlength(l)) for l in lines) + (int(3 * S) if style == "transcript" else 0)
    lh = int(18 * S)
    tail = int(8 * S)
    w = full_w + int(24 * S) + tail
    h = lh * len(lines) + int(18 * S)

    def shape(md, pad):
        rx0 = pad + (tail if tail_left else 0)
        rx1 = rx0 + w - tail
        rad = min(14 * S, h / 2)
        md.rounded_rectangle([rx0, pad, rx1, pad + h], radius=rad, fill=255)
        mid = pad + h / 2
        if tail_left:
            md.polygon([(rx0 + 1, mid - 5 * S), (pad, mid), (rx0 + 1, mid + 5 * S)], fill=255)
        else:
            md.polygon([(rx1 - 1, mid - 5 * S), (pad + w, mid), (rx1 - 1, mid + 5 * S)], fill=255)

    img, pad = surface((w, h), 0, dark, shape=shape, alpha=0.96)
    d = ImageDraw.Draw(img)
    x0 = pad + (tail if tail_left else 0) + 12 * S
    y = pad + 9 * S
    left = shown
    color = col("ink2", dark) if style == "transcript" else col("ink", dark)
    last_end = (x0, y)
    for l in _wrap(text, f, maxw):
        part, left = left[: len(l)], left[len(l):].lstrip("\n ") if len(left) > len(l) else ""
        d.text((x0, y), part, font=f, fill=color)
        last_end = (x0 + f.getlength(part), y)
        y += lh
        if not left:
            break
    if style == "transcript" and (age % 1.0) < 0.5:
        d.rectangle([last_end[0] + 1, last_end[1] + 2 * S, last_end[0] + 1 + 1.5 * S, last_end[1] + 17 * S], fill=col("canopy", dark))
    return img, bubble_opacity(text, age) if style == "say" else 1.0


def trail_and_ripple(size, origin, trail, ripple, *, S: float, dark: bool):
    """자국 점들과 누름 물결 (화면 좌표 → 이 그림 좌표). ripple = (x, y, 나이초) 또는 None."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    k = SS
    big = Image.new("RGBA", (size[0] * k, size[1] * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    for (px, py), dia, a in trail:
        x, y = (px - origin[0]) * k, (py - origin[1]) * k
        r = dia * S * k / 2
        d.ellipse([x - r, y - r, x + r, y + r], fill=col("canopy", dark, a))
    if ripple:
        rx, ry, age = ripple
        kk = max(0.0, age / 0.6)
        if kk < 1:
            r = 13 * S * (0.4 + 1.2 * kk) * k
            x, y = (rx - origin[0]) * k, (ry - origin[1]) * k
            d.ellipse([x - r, y - r, x + r, y + r], outline=col("canopy", dark, max(0, 0.7 * (1 - kk))), width=int(2 * S * k))
    img = big.resize(size, Image.LANCZOS)
    return img


def premultiplied_bgra(img: Image.Image) -> bytes:
    """UpdateLayeredWindow 용: 미리 곱한 BGRA."""
    import numpy as np

    a = np.asarray(img.convert("RGBA"), dtype=np.uint16)
    al = a[..., 3:4]
    rgb = a[..., :3] * al // 255
    out = np.concatenate([rgb[..., 2:3], rgb[..., 1:2], rgb[..., 0:1], al], axis=-1).astype(np.uint8)
    return out.tobytes()


if __name__ == "__main__":  # 상태 그림 한 장으로 보기: python render.py out.png [dark]
    import sys

    dark = len(sys.argv) > 2 and sys.argv[2] == "dark"
    S = 2.0
    states = ["idle", "listening", "thinking", "working", "paused", "error", "done"]
    labels = ["", "듣는 중", "생각 중", "하는 중", "멈춤", "검색 버튼을 못 찾았어요", "끝"]
    cell = int(150 * S)
    sheet = Image.new("RGBA", (cell * len(states), int(cell * 1.25)), (24, 26, 31, 255) if dark else (236, 238, 242, 255))
    for i, (st, lb) in enumerate(zip(states, labels)):
        b, tip = buddy(st, S=S, dark=dark, now=0.35, mic=0.6, burst=0.2 if st == "done" else None)
        bx = i * cell + cell // 2 - b.size[0] // 2
        sheet.alpha_composite(b, (bx, int(10 * S)))
        if lb:
            p, _ = label_pill(st, lb, S=S, dark=dark, now=0.4)
            sheet.alpha_composite(p, (i * cell + cell // 2 - p.size[0] // 2, int(10 * S) + b.size[0] // 2 + int(22 * S)))
    bub, _ = speech_bubble("네, 들을 수 있습니다. 무엇을 도와드릴까요?", "say", 2.0, S=S, dark=dark)
    sheet.alpha_composite(bub, (int(20 * S), int(cell * 1.25) - bub.size[1] - int(6 * S)))
    cp, _ = confirm_pill("가족방 나가기", 7.2, 10, S=S, dark=dark)
    sheet.alpha_composite(cp, (sheet.size[0] - cp.size[0] - int(20 * S), int(cell * 1.25) - cp.size[1] - int(10 * S)))
    tr, _ = speech_bubble("철수 대화방 열어줘", "transcript", 0.2, S=S, dark=dark)
    sheet.alpha_composite(tr, (int(20 * S) + bub.size[0] + int(20 * S), int(cell * 1.25) - tr.size[1] - int(6 * S)))
    sheet.save(sys.argv[1] if len(sys.argv) > 1 else "states.png")
