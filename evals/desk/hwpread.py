"""한글(.hwp 5.x) 파일을 한글 프로그램 없이 읽음: 문단 글, 글자 모양, 정렬, 자동 번호, 표 칸.

한글을 띄워 읽으면 '접근 허용' 보안 창이 뜨고, 그 창이 다른 창 뒤에 숨으면 채점이 멈췄음 (2026-12-22). 그래서 파일을 바로 읽는다.
형식: 한컴 공개 문서 '한글 문서 파일 형식 5.0'. OLE 안의 DocInfo·BodyText/SectionN = (압축된) 레코드 줄.
"""
from __future__ import annotations

import struct
import sys
import zlib

import olefile

ALIGN = {0: "양쪽", 1: "왼쪽", 2: "오른쪽", 3: "가운데", 4: "배분", 5: "나눔"}
HEAD = {0: "", 1: "개요", 2: "번호", 3: "글머리표"}


def _records(b: bytes):
    i = 0
    while i + 4 <= len(b):
        h = struct.unpack_from("<I", b, i)[0]
        i += 4
        n = h >> 20
        if n == 0xFFF:
            n = struct.unpack_from("<I", b, i)[0]
            i += 4
        yield h & 0x3FF, (h >> 10) & 0x3FF, b[i:i + n]
        i += n


def _text(b: bytes) -> str:
    w = struct.unpack(f"<{len(b) // 2}H", b[:len(b) // 2 * 2])
    out, i = [], 0
    while i < len(w):
        c = w[i]
        if c >= 32:
            out.append(c)
        elif c in (0, 10, 13, *range(24, 32)):  # 한 글자짜리 제어 문자
            if c == 10:
                out.append(10)
        else:  # 표·필드 같은 제어: 8글자 자리를 차지
            if c == 9:
                out.append(9)
            i += 7
        i += 1
    return struct.pack(f"<{len(out)}H", *out).decode("utf-16-le", "replace")


def read(path: str) -> dict:
    """{'paras': [본문 문단 {text, bold, pt, align, head}], 'tables': [[[칸 글]]], 'text': 모든 글(줄바꿈으로)}"""
    with olefile.OleFileIO(path) as o:
        flags = struct.unpack_from("<I", o.openstream("FileHeader").read(), 36)[0]
        if flags & 2:
            raise ValueError("암호가 걸린 문서")
        get = lambda n: zlib.decompress(o.openstream(n).read(), -15) if flags & 1 else o.openstream(n).read()  # noqa: E731
        info = get("DocInfo")
        secs = sorted((e for e in o.listdir() if e[0] == "BodyText"), key=lambda e: int(e[1][7:]))
        body = [get("/".join(e)) for e in secs]
    chars, shapes = [], []
    for tag, _, d in _records(info):
        if tag == 21:  # 글자 모양
            size, attr = struct.unpack_from("<iI", d, 42)
            chars.append({"bold": bool(attr & 2), "pt": round(size / 100, 1)})
        elif tag == 25:  # 문단 모양
            a = struct.unpack_from("<I", d, 0)[0]
            shapes.append({"align": ALIGN.get(a >> 2 & 7, "?"), "head": HEAD.get(a >> 23 & 3, "?")})
    paras, tables, every = [], [], []
    for b in body:
        cur = cell = None
        for tag, level, d in _records(b):
            if tag == 66:  # 문단 머리
                cur = {"text": "", "bold": False, "pt": 0.0, **shapes[struct.unpack_from("<H", d, 8)[0]]}
                if level == 0:
                    cell = None
                    paras.append(cur)
                every.append(cur)
                if cell is not None:
                    cell.append(cur)
            elif tag == 67 and cur is not None:
                cur["text"] = _text(d)
            elif tag == 68 and cur is not None and len(d) >= 8:
                cur.update(chars[struct.unpack_from("<I", d, 4)[0]])
            elif tag == 77:  # 표
                rows, cols = struct.unpack_from("<HH", d, 4)
                tables.append([[None] * cols for _ in range(rows)])
            elif tag == 72 and tables and len(d) >= 16:  # 칸
                c, r = struct.unpack_from("<HH", d, 8)
                if r < len(tables[-1]) and c < len(tables[-1][0]):
                    cell = tables[-1][r][c] = []
    text = [[["\n".join(p["text"] for p in (c or [])).strip() for c in row] for row in t] for t in tables]
    return {"paras": paras, "tables": text, "text": "\n".join(p["text"] for p in every)}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    r = read(sys.argv[1])
    for p in r["paras"]:
        print(p)
    for t in r["tables"]:
        for row in t:
            print(row)
