"""더 어려운 L자 평면도 (방 7개, 칸막이 6개, 문 6개) 그림 + 채점용 정답(spec) 만들기 (2026-12-21).

출력: D:\\freefall\\desk\\in\\도면3.png, 같은 폴더 plan3.json
spec: {"W","H","t","height","walls":[[x0,y0,x1,y1],...]}  mm, 원점은 왼쪽 아래, 바깥 고리 벽은 W,H,t 로 따로.
"""
import json
import os

from PIL import Image, ImageDraw, ImageFont

OUT = r"D:\freefall\desk\in"
W_MM, H_MM, T, TI, HT = 16000, 12000, 200, 150, 2700

# 칸막이: (방향, 위치, 시작, 끝, 문 시작, 문 폭)  위치·시작·끝은 mm, 두께 TI
OUTER = [[0, 0, 16000, 200], [15800, 0, 16000, 7000], [10000, 6800, 16000, 7000],
         [10000, 6800, 10200, 12000], [0, 11800, 10200, 12000], [0, 0, 200, 12000]]
PARTS = [
    ("v", 6000, 200, 11800, 5000, 900),
    ("h", 6800, 6150, 10000, 7500, 900),
    ("v", 11000, 200, 6800, 2000, 900),
    ("h", 4000, 200, 6000, 2500, 800),
    ("h", 8500, 200, 6000, 3500, 800),
    ("v", 3000, 8650, 11800, 10000, 800),
]
ROOMS = [("거실", 8500, 3200), ("방A", 13500, 3500), ("주방", 8000, 9500), ("욕실", 3000, 2000),
         ("방B", 3000, 6200), ("방C", 1500, 10200), ("방D", 4500, 10200)]


def wall_rects():
    out = []
    for o, p, a, b, d0, dw in PARTS:
        for s0, s1 in [(a, d0), (d0 + dw, b)]:
            out.append([p, s0, p + TI, s1] if o == "v" else [s0, p, s1, p + TI])
    return out


def main():
    s = 0.065
    ox, oy = 230, 200
    Wp, Hp = int(ox + W_MM * s + 140), int(oy + H_MM * s + 260)
    im = Image.new("RGB", (Wp, Hp), "white")
    d = ImageDraw.Draw(im)
    F = lambda n: ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf", n)
    X = lambda mm: ox + mm * s
    Y = lambda mm: oy + (H_MM - mm) * s  # 원점 왼쪽 아래
    G = (60, 60, 60)
    for x0, y0, x1, y1 in OUTER + wall_rects():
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

    tick_x([0, 2500, 3500, 6000, 7500, 10000, 11000, 16000], oy - 40)
    tick_x([3000], oy - 80)
    tick_y([0, 2000, 4000, 5000, 6800, 7000, 8500, 10000, 12000], ox - 40)
    d.text((30, 20), "평면도 3  (단위 mm, 원점 = 왼쪽 아래, 눈금은 벽·문의 시작 좌표)", fill="black", font=F(30))
    y0 = oy + H_MM * s + 30
    for i, line in enumerate([
        f"L자 집: 바깥 꼭짓점 (0,0)(16000,0)(16000,7000)(10000,7000)(10000,12000)(0,12000), 바깥 벽 두께 {T}은 안쪽으로 · 모든 벽 높이 {HT}",
        f"칸막이 두께 {TI} (눈금 좌표에서 위/오른쪽으로): x=6000 세로(전체) · y=6800 가로(x 6000 벽~x 10000) · x=11000 세로(아래~y 6800)",
        "                y=4000 가로(왼쪽~x 6000) · y=8500 가로(왼쪽~x 6000) · x=3000 세로(y 8500 벽 위쪽)",
        "문: x=6000 벽 y 5000~5900 · y=6800 벽 x 7500~8400 · x=11000 벽 y 2000~2900 · y=4000 벽 x 2500~3300 · y=8500 벽 x 3500~4300 · x=3000 벽 y 10000~10800",
    ]):
        d.text((30, y0 + i * 34), line, fill="black", font=F(16))
    os.makedirs(OUT, exist_ok=True)
    im.save(os.path.join(OUT, "도면3.png"))
    spec = {"W": W_MM, "H": H_MM, "t": T, "height": HT, "ring": False, "walls": OUTER + wall_rects()}
    json.dump(spec, open(os.path.join(OUT, "plan3.json"), "w"), indent=1)
    print("ok", im.size, len(spec["walls"]), "wall pieces")


if __name__ == "__main__":
    main()
