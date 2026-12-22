"""어려운 평면도 (방 5개, 칸막이 4개, 문 4개) 그림 + 채점용 정답(spec) 만들기 (2026-12-21).

출력: D:\\freefall\\desk\\in\\도면2.png, 같은 폴더 plan2.json
spec: {"W","H","t","height","walls":[[x0,y0,x1,y1],...]}  mm, 원점은 왼쪽 아래, 바깥 고리 벽은 W,H,t 로 따로.
"""
import json
import os

from PIL import Image, ImageDraw, ImageFont

OUT = r"D:\freefall\desk\in"
W_MM, H_MM, T, TI, HT = 12000, 9000, 200, 150, 2700

# 칸막이: (방향, 위치, 시작, 끝, 문 시작, 문 폭)  위치·시작·끝은 mm, 두께 TI
PARTS = [
    ("v", 4000, T, H_MM - T, 3000, 900),          # A: x=4000 세로, 문 y 3000~3900
    ("h", 5000, 4000 + TI, W_MM - T, 6000, 900),  # B: y=5000 가로, 문 x 6000~6900
    ("v", 8000, 5000 + TI, H_MM - T, 6500, 800),  # C: x=8000 세로(위쪽), 문 y 6500~7300
    ("h", 2500, T, 4000, 1500, 800),              # D: y=2500 가로(왼쪽), 문 x 1500~2300
]
ROOMS = [("거실", 6500, 2500), ("방1", 2000, 6000), ("방2", 6000, 7200), ("방3", 10000, 7200), ("욕실", 2000, 1200)]


def wall_rects():
    out = []
    for o, p, a, b, d0, dw in PARTS:
        for s0, s1 in [(a, d0), (d0 + dw, b)]:
            out.append([p, s0, p + TI, s1] if o == "v" else [s0, p, s1, p + TI])
    return out


def main():
    s = 0.085
    ox, oy = 230, 200
    Wp, Hp = int(ox + W_MM * s + 140), int(oy + H_MM * s + 260)
    im = Image.new("RGB", (Wp, Hp), "white")
    d = ImageDraw.Draw(im)
    F = lambda n: ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf", n)
    X = lambda mm: ox + mm * s
    Y = lambda mm: oy + (H_MM - mm) * s  # 원점 왼쪽 아래
    G = (60, 60, 60)
    d.rectangle([X(0), Y(H_MM), X(W_MM), Y(0)], fill=G)
    d.rectangle([X(T), Y(H_MM - T), X(W_MM - T), Y(T)], fill="white")
    for x0, y0, x1, y1 in wall_rects():
        d.rectangle([X(x0), Y(y1), X(x1), Y(y0)], fill=G)
    for o, p, a, b, d0, dw in PARTS:
        txt = f"문 {dw}"
        if o == "v":
            d.text((X(p + TI) + 6, Y(d0 + dw / 2) - 12), txt, fill=(110, 110, 110), font=F(18))
        else:
            d.text((X(d0 + dw / 2) - 25, Y(p) + 4), txt, fill=(110, 110, 110), font=F(18))
    for name, x, y in ROOMS:
        d.text((X(x) - 25, Y(y) - 15), name, fill="black", font=F(28))
    blue = (20, 40, 220)

    def tick_x(xs, yy):  # 위쪽 x 좌표 눈금
        d.line([X(0), yy, X(W_MM), yy], fill=blue, width=2)
        for x in xs:
            d.line([X(x), yy - 8, X(x), yy + 8], fill=blue, width=2)
            t = str(x)
            w = d.textlength(t, font=F(17))
            d.text((X(x) - w / 2, yy - 30), t, fill=blue, font=F(17))

    def tick_y(ys, xx):
        d.line([xx, Y(0), xx, Y(H_MM)], fill=blue, width=2)
        for y in ys:
            d.line([xx - 8, Y(y), xx + 8, Y(y)], fill=blue, width=2)
            t = str(y)
            w = d.textlength(t, font=F(17))
            d.text((xx - w - 12, Y(y) - 11), t, fill=blue, font=F(17))

    tick_x([0, 1500, 2300, 4000, 6000, 6900, 8000, 12000], oy - 40)
    tick_y([0, 2500, 3000, 3900, 5000, 6500, 7300, 9000], ox - 40)
    d.text((30, 20), "평면도 2  (단위 mm, 원점 = 왼쪽 아래, 눈금은 벽·문의 시작 좌표)", fill="black", font=F(30))
    y0 = oy + H_MM * s + 30
    for i, line in enumerate([
        f"바깥 {W_MM} × {H_MM}, 바깥 벽 두께 {T} · 안쪽 칸막이 두께 {TI} (눈금 좌표에서 위/오른쪽으로 {TI}) · 모든 벽 높이 {HT}",
        "칸막이: x=4000 세로(전체) · y=5000 가로(x 4000 벽부터 오른쪽 끝까지) · x=8000 세로(y 5000 벽 위쪽) · y=2500 가로(왼쪽 끝~x 4000 벽)",
        "문: x=4000 벽 y 3000~3900 · y=5000 벽 x 6000~6900 · x=8000 벽 y 6500~7300 · y=2500 벽 x 1500~2300",
    ]):
        d.text((30, y0 + i * 34), line, fill="black", font=F(19))
    os.makedirs(OUT, exist_ok=True)
    im.save(os.path.join(OUT, "도면2.png"))
    spec = {"W": W_MM, "H": H_MM, "t": T, "height": HT, "walls": wall_rects()}
    json.dump(spec, open(os.path.join(OUT, "plan2.json"), "w"), indent=1)
    print("ok", im.size, len(spec["walls"]), "wall pieces")


if __name__ == "__main__":
    main()
