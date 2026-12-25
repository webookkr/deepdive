"""Reads .hwp 5.x documents without the 한글 program: paragraphs, tables.

Written from Hancom's published format description (한글 문서 파일 형식 5.0); see THIRD_PARTY.md.
DocInfo and BodyText/SectionN inside the OLE file are rows of (compressed) records."""
from __future__ import annotations

import struct
import zlib

import olefile

ALIGN = {0: "justify", 1: "left", 2: "right", 3: "center", 4: "distribute", 5: "divide"}
HEAD = {0: "", 1: "outline", 2: "number", 3: "bullet"}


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
        elif c in (0, 10, 13, *range(24, 32)):  # control characters of one unit
            if c == 10:
                out.append(10)
        else:  # tables, fields: these take 8 units
            if c == 9:
                out.append(9)
            i += 7
        i += 1
    return struct.pack(f"<{len(out)}H", *out).decode("utf-16-le", "replace")


def read(path: str) -> dict:
    """{'paras': [body paragraph {text, bold, pt, align, head}], 'tables': [[[cell text]]], 'text': everything}"""
    with olefile.OleFileIO(path) as o:
        flags = struct.unpack_from("<I", o.openstream("FileHeader").read(), 36)[0]
        if flags & 2:
            raise ValueError("the document has a password")
        get = lambda n: zlib.decompress(o.openstream(n).read(), -15) if flags & 1 else o.openstream(n).read()  # noqa: E731
        info = get("DocInfo")
        secs = sorted((e for e in o.listdir() if e[0] == "BodyText"), key=lambda e: int(e[1][7:]))
        body = [get("/".join(e)) for e in secs]
    chars, shapes = [], []
    for tag, _, d in _records(info):
        if tag == 21:  # character shape
            size, attr = struct.unpack_from("<iI", d, 42)
            chars.append({"bold": bool(attr & 2), "pt": round(size / 100, 1)})
        elif tag == 25:  # paragraph shape
            a = struct.unpack_from("<I", d, 0)[0]
            shapes.append({"align": ALIGN.get(a >> 2 & 7, "?"), "head": HEAD.get(a >> 23 & 3, "?")})
    paras, tables, every = [], [], []
    for b in body:
        cur = cell = None
        for tag, level, d in _records(b):
            if tag == 66:  # paragraph header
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
            elif tag == 77:  # table
                rows, cols = struct.unpack_from("<HH", d, 4)
                tables.append([[None] * cols for _ in range(rows)])
            elif tag == 72 and tables and len(d) >= 16:  # cell
                c, r = struct.unpack_from("<HH", d, 8)
                if r < len(tables[-1]) and c < len(tables[-1][0]):
                    cell = tables[-1][r][c] = []
    text = [[["\n".join(p["text"] for p in (c or [])).strip() for c in row] for row in t] for t in tables]
    return {"paras": paras, "tables": text, "text": "\n".join(p["text"] for p in every)}
