"""What really stands in a saved file, read without starting any program. Empty cells are shown."""
from __future__ import annotations

import os
import re
import zipfile
from html import unescape

MOST = 5_000_000  # larger files are not read


def _runs(xml: str, tag: str) -> str:
    return unescape("".join(re.findall(rf"<(?:\w+:)?{tag}(?:\s[^>]*)?>([^<]*)<", xml)))


def _col(name: str) -> int:
    n = 0
    for c in name:
        n = n * 26 + ord(c) - 64
    return n


def _sheet(z: zipfile.ZipFile) -> str:
    names = z.namelist()
    raw = z.read("xl/sharedStrings.xml").decode("utf-8") if "xl/sharedStrings.xml" in names else ""
    words = [_runs(m, "t") for m in re.findall(r"<(?:\w+:)?si>(.*?)</(?:\w+:)?si>", raw, re.S)]
    out = []
    for n in sorted(x for x in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", x)):
        cells = {}
        for at, body in re.findall(r"<(?:\w+:)?c((?:\s[^>]*[^/>])?)>(.*?)</(?:\w+:)?c>", z.read(n).decode("utf-8"), re.S):
            r = re.search(r'\br="([A-Z]+)(\d+)"', at)
            v = _runs(body, "v") if "inlineStr" not in at else _runs(body, "t")
            if r and v != "":
                cells[int(r[2]), _col(r[1])] = words[int(v)] if re.search(r'\bt="s"', at) else v
        if cells:
            rows, cols = [k[0] for k in cells], [k[1] for k in cells]
            out.append(f"[{os.path.basename(n)[:-4]}] from row {min(rows)}\n" + "\n".join(
                " | ".join(cells.get((r, c), "(empty)") for c in range(min(cols), max(cols) + 1)) for r in range(min(rows), min(max(rows), min(rows) + 60) + 1)))
    return "\n".join(out)


def text(path: str) -> str:
    """The text in the file; '' for a kind that is not known or cannot be read."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if os.path.getsize(path) > MOST:
            return ""
        if ext in (".txt", ".csv", ".md"):
            b = open(path, "rb").read()
            for enc in ("utf-16" if b[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "cp949"):
                try:
                    return b.decode(enc).strip()
                except UnicodeDecodeError:
                    pass
            return ""
        if ext == ".hwp":
            from . import hwpread

            d = hwpread.read(path)
            return "\n".join([p["text"] for p in d["paras"] if p["text"].strip()] + ["(table)\n" + "\n".join(" | ".join(c or "(empty)" for c in r) for r in t) for t in d["tables"]])
        if ext in (".xlsx", ".pptx", ".docx", ".hwpx"):
            with zipfile.ZipFile(path) as z:
                if ext == ".xlsx":
                    return _sheet(z)
                pat = {".pptx": r"ppt/slides/slide\d+\.xml", ".docx": r"word/document\.xml", ".hwpx": r"Contents/section\d+\.xml"}[ext]
                out = []
                for n in sorted((x for x in z.namelist() if re.fullmatch(pat, x)), key=lambda x: int(re.search(r"(\d*)\.xml", x)[1] or 0)):
                    lines = [s for s in (_runs(m, "t") for m in re.findall(r"<(?:\w+:)?p(?:\s[^>]*)?>(.*?)</(?:\w+:)?p>", z.read(n).decode("utf-8"), re.S)) if s.strip()]
                    out.append((f"[slide {len(out) + 1}]\n" if ext == ".pptx" else "") + "\n".join(lines))
                return "\n".join(out)
    except Exception:  # noqa: BLE001 still being written, or broken
        pass
    return ""
