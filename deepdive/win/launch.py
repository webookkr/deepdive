"""Starting ordinary programs by the name the user knows them by, or a document in a program. No command windows, no scripts."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import shutil
import subprocess

from .. import files
from ..web_hand import Trouble

ALIAS = {"엑셀": "excel", "워드": "winword", "word": "winword", "파워포인트": "powerpnt", "피피티": "powerpnt", "powerpoint": "powerpnt", "hwp": "한글", "아래한글": "한글", "hcell": "한셀", "hshow": "한쇼",
         "메모장": "notepad", "그림판": "mspaint", "paint": "mspaint", "탐색기": "explorer", "파일 탐색기": "explorer", "file explorer": "explorer", "설정": "ms-settings:", "settings": "ms-settings:"}
PLAIN = {"notepad", "calc", "mspaint", "explorer", "write", "charmap", "control", "snippingtool", "magnify", "winword", "excel", "powerpnt"}  # may be found through PATH


def parts(what: str) -> tuple:
    """'엑셀 D:\\표.csv' -> (excel, D:\\표.csv)"""
    what = what.strip()
    m = re.fullmatch(r"\"?([^\"\\/:]+?)\"?\s+\"?([A-Za-z]:\\[^\"]+)\"?", what)
    name, doc = (m[1], m[2].strip()) if m else (what.strip('"'), "")
    return ALIAS.get(name.lower(), name), doc


def start(what: str) -> str:
    name, doc = parts(what)
    if not name:
        raise Trouble("launch needs the name of a program")
    if files.SHELL.search(name) or doc and files.SCRIPT.search(doc):
        raise Trouble("command windows and scripts are not started; use the program that does this job")
    if name.startswith(("http:", "https:", "www.")):
        raise Trouble("web pages are opened with open <address>")
    if doc and not os.path.exists(doc):
        raise Trouble(f"there is no such file: {doc}")
    if re.match(r"[A-Za-z]:\\", name):
        if not os.path.exists(name):
            raise Trouble(f"there is no such file: {name}")
        if not os.path.isdir(name) and not files.PLAIN.search(name) and not name.lower().endswith((".exe", ".lnk")):  # an .exe path only comes this far when the user wrote it
            raise Trouble("this kind of file is not opened")
        target = name
    elif name == "ms-settings:":
        target = name
    elif re.search(r"[\\/:]", name):
        raise Trouble("write the name of a program, or a full path")
    else:
        target = find(name)
    if not target:
        raise Trouble(f"no program called '{name}' was found in the Start menu")
    if not _open(target, f'"{doc}"' if doc else None):
        raise Trouble(f"Windows could not start {name}")
    return target


def _open(target: str, params: str | None = None) -> bool:
    """ShellExecuteEx without its own error window (nobody could press that one away)."""
    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE)]
    d = os.path.dirname(target) if os.path.isfile(target) else None
    s = SEI(cbSize=ctypes.sizeof(SEI), fMask=0x400, lpVerb="open", lpFile=target, lpParameters=params, lpDirectory=d, nShow=1)
    ctypes.windll.ole32.CoInitialize(None)  # Store apps need COM in this thread
    return bool(ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(s)))


def find(name: str) -> str:
    """The program behind a name: Windows' own list, then the Start menu and the desktop, then Store apps."""
    if name.lower().removesuffix(".exe") in PLAIN and (p := shutil.which(name) or shutil.which(name + ".exe")):
        return p
    import winreg
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name.removesuffix('.exe')}.exe") as k:
                p = os.path.expandvars(winreg.QueryValue(k, None)).strip('"')
                if os.path.exists(p):
                    return p
        except OSError:
            pass
    key = name.lower().replace(" ", "")
    roots = [os.path.join(os.environ.get(v, ""), r"Microsoft\Windows\Start Menu\Programs") for v in ("APPDATA", "PROGRAMDATA")]
    roots += [os.path.join(os.path.expanduser("~"), "Desktop"), os.path.join(os.environ.get("PUBLIC", ""), "Desktop")]
    links = [os.path.join(dp, f) for r in roots for dp, _, fn in os.walk(r) for f in fn if f.lower().endswith(".lnk")]
    fits = lambda n: key in n.lower().replace(" ", "") and not files.SHELL.search(n) and not re.search(r"uninstall|제거", n, re.I)  # noqa: E731
    if hits := [p for p in links if fits(os.path.splitext(os.path.basename(p))[0])]:
        return min(hits, key=len)

    class INFO(ctypes.Structure):  # the name shown differs from the file name for some programs
        _fields_ = [("hIcon", wt.HANDLE), ("iIcon", ctypes.c_int), ("dwAttributes", wt.DWORD), ("name", wt.WCHAR * 260), ("type", wt.WCHAR * 80)]
    info, hits = INFO(), []
    for p in links:
        if ctypes.windll.shell32.SHGetFileInfoW(p, 0, ctypes.byref(info), ctypes.sizeof(info), 0x200) and fits(info.name):
            hits.append((len(info.name), p))
    if hits:
        return min(hits)[1]
    try:  # Store apps have no link file. Fixed text, nothing of the request goes in
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ForEach-Object { $_.Name + [char]9 + $_.AppID }"], capture_output=True, timeout=10, creationflags=0x08000000).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    apps = sorted((len(n), i.strip()) for n, i in (x.split("\t", 1) for x in out.splitlines() if "\t" in x) if fits(n))
    return "shell:AppsFolder\\" + apps[0][1] if apps else ""
