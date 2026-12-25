"""Files the request names, and whether they were really saved. Nothing here needs Windows."""
from __future__ import annotations

import os
import re
import time

PATH = r"([A-Za-z]:\\[^\"'<>|*?:\n]*?\.\w{1,5})"
# opening one of these means running a command
SCRIPT = re.compile(r"\.(ps1|psm1|bat|cmd|com|vbs|vbe|js|jse|wsf|wsh|hta|reg|scr|msi|msix|appx|lnk|url|pif|cpl|inf|jar|py|pyw|exe|dll|sys)$", re.I)
PLAIN = re.compile(r"\.(txt|md|csv|tsv|hwp|hwpx|cell|show|xlsx?|docx?|pptx?|pdf|rtf|odt|ods|odp|png|jpe?g|gif|bmp|webp|html?|json|xml|dxf|dwg|svg)$", re.I)
SHELL = re.compile(r"(^|[\\/])(windows ?)?(power ?shell(_ise)?|pwsh|cmd|command prompt|wt|(windows ?)?terminal|wscript|cscript|mshta|git ?bash|bash|wsl|regedit|registry editor|python\w*|node|run ?dll ?32|msiexec)(\.exe|\.lnk)?$|^(윈도우 ?)?(파워 ?셸|파워 ?쉘|명령 ?프롬프트|터미널|레지스트리 편집기)$", re.I)


def wanted(goal: str) -> list:
    """Where the request wants something saved."""
    ko = re.findall(PATH + r"[\"']?\s*(?:으로|로|에)\s*(?:다시\s*)?저장", goal)
    en = re.findall(r"(?:save|store|export|write)\b[^\n]*?\b(?:as|to|in|at)\s+[\"']?" + PATH, goal, re.I)
    return list(dict.fromkeys(ko + en))


def named(goal: str) -> list:
    return re.findall(PATH, goal)


def same(a: str, b: str) -> bool:
    n = lambda p: re.sub(r"[\\/]+", "/", p.strip().strip("\"'")).lower()  # noqa: E731
    return n(a) == n(b)


def saved(path: str, since: float = 0) -> str:
    """Is the file really there? Looked at before anything is reported as saved."""
    if not os.path.isfile(path):
        d, base = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
        near = [f for f in (os.listdir(d) if os.path.isdir(d) else []) if base and f.startswith(base) and not f.startswith("~$")][:4]
        return f"MISSING: {path}" + (f" (similar names: {', '.join(near)})" if near else "")
    s = os.stat(path)
    return f"{'OLD FILE' if since and s.st_mtime < since - 2 else 'SAVED'}: {path} ({s.st_size} bytes, written {time.strftime('%H:%M:%S', time.localtime(s.st_mtime))})"


def report(path: str, since: float = 0) -> str:
    """saved() and, for a file written just now, what stands in it. Older files of the user are not opened."""
    got = saved(path, since)
    if got.startswith("SAVED") and time.time() - os.path.getmtime(path) < 3600:
        from . import filetext
        body = filetext.text(path)
        got += f"\nWhat stands in the file (hold it against the request, nothing may be missing):\n{body[:1500]}" if body else "\n(the text in the file could not be read, or it is empty)"
    return got


def clash(path: str, kind: str) -> bool:
    """Does the chosen file type of a save window differ from the ending of the name? (It would become report.hwp.hwpx.)"""
    ext = re.search(r"\.(\w{1,5})$", path.strip().strip('"'))
    have = [x.lower() for x in re.findall(r"\*\.(\w+|\*)", kind)]
    return bool(ext and have and "*" not in have and ext[1].lower() not in have)


def not_yet(goal: str, title: str) -> str:
    """The file the request wants opened, when this window shows another one. Only for titles like 'document - program'."""
    want = re.findall(PATH + r"[\"']?\s*(?:파일)?\s*(?:을|를)?\s*(?:[가-힣A-Za-z]+(?:으로|로|에서)\s*)?(?:열|연 |켜)", goal) + re.findall(r"\bopen\s+[\"']?" + PATH, goal, re.I)
    part = re.split(r"\s+[-—–]\s+", title)
    if not want or len(part) < 2:
        return ""
    doc = re.sub(r"[\s*•]+$|^\*", "", " - ".join(part[:-1])).lower()
    names = [p.replace("/", "\\").rsplit("\\", 1)[-1].lower() for p in want]
    return "" if any(doc in (n, os.path.splitext(n)[0]) or n in doc for n in names) else want[-1].rsplit("\\", 1)[-1]
