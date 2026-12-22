"""라이브 모드에서 모델이 쓰는 PC 도구 (live.py 가 부른다). 결과는 글자로 모델에게 돌아간다.

ui     창의 화면 요소 목록(UI Automation): 종류 | 이름 | 위치(창 기준 0~1000)
python 모델이 쓴 파이썬 코드를 이 PC 에서 실행하고 출력을 돌려준다 (작업 폴더 D:\\freefall\\work)
open   앱 실행 또는 주소 열기
key_combo  ctrl+a 같은 단축키를 그 창에 보냄
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time
import webbrowser

import ground  # 화면 요소 작업은 ground 의 전용 스레드에서만 (다른 스레드면 프로그램이 죽음: 측정)

WORK_DIR = os.environ.get("FREEFALL_WORK", r"D:\freefall\work")
PY_TIMEOUT_S = 30
UI_MAX = 250
u32 = ctypes.windll.user32

SKIP_TYPES = {"PaneControl", "GroupControl", "CustomControl", "ToolBarControl", "SeparatorControl", "ScrollBarControl",
              "ThumbControl", "TitleBarControl"}


def _walk(auto, top: int, words: list[str]):
    r = wt.RECT()
    u32.GetWindowRect(top, ctypes.byref(r))
    w, h = max(1, r.right - r.left), max(1, r.bottom - r.top)
    out = []
    w_root = auto.ControlFromHandle(top)
    for c, depth in auto.WalkControl(w_root, maxDepth=30):
        t = c.ControlTypeName
        name = (c.Name or "").strip()
        if t in SKIP_TYPES and not name:
            continue
        if not name and t not in ("EditControl", "ComboBoxControl"):
            continue
        b = c.BoundingRectangle
        if b.right <= b.left or b.bottom <= b.top:
            continue  # 화면 밖·숨은 요소
        line = f"{t.removesuffix('Control')} | {name[:80]} | {int(((b.left + b.right) / 2 - r.left) / w * 1000)},{int(((b.top + b.bottom) / 2 - r.top) / h * 1000)}"
        if t in ("EditControl", "ComboBoxControl", "SpinnerControl"):
            try:  # 입력칸은 지금 값도 보여 줌 (채운 값 확인용)
                v = c.GetValuePattern().Value
                line += f" | value: {(v or '')[:40]}"
            except Exception:  # noqa: BLE001
                pass
        if c.ControlTypeName == "TabItemControl":
            try:
                p = c.GetPattern(auto.PatternId.SelectionItemPattern)
                if p and p.IsSelected:
                    line += " | selected"
            except Exception:  # noqa: BLE001
                pass
        # 짧은 영어(예: 'X', 'Y')는 이름이 똑같을 때만 (2026-12-22: '기록 마커'가 '기록' 패널만 잡혀 r24 실패), 나머지는 줄 어디든 들어 있으면
        if words and not any((name.casefold() == x) if len(x) <= 2 and x.isascii() else (x in line.lower()) for x in words):
            continue
        out.append(line)
        if len(out) >= UI_MAX:
            out.append(f"... (stopped at {UI_MAX} elements; use ui <filter words> to narrow)")
            break
    return out


def ui_list(hwnd: int, flt: str = "", log=print) -> str:
    t = time.time()
    words = [x.lower() for x in flt.split()] if flt else []
    # 'tab' 처럼 영어로 거르면 종류 이름(Tab, Button ...)에도 걸림
    lines = ground._run(_walk, hwnd, words, wait=20)
    if lines is None:
        return "could not read the UI elements (timeout)"
    log(f"  ▶ ui {flt} → {len(lines)}개 ({time.time() - t:.1f}s)")
    head = f"{len(lines)} elements (type | name | x,y on 0-1000 of the window){' matching ' + flt if flt else ''}:\n"
    return head + "\n".join(lines)


INTERACTIVE = ("EditControl", "ComboBoxControl", "ButtonControl", "CheckBoxControl", "RadioButtonControl",
               "ListItemControl", "MenuItemControl", "TabItemControl", "HyperlinkControl", "SplitButtonControl",
               "TreeItemControl", "DataItemControl", "SpinnerControl", "SliderControl")


FIELDS = ("EditControl", "ComboBoxControl", "SpinnerControl")


def _find(auto, top: int, name: str, fields_only: bool = False):
    r = wt.RECT()
    u32.GetWindowRect(top, ctypes.byref(r))
    w, h = max(1, r.right - r.left), max(1, r.bottom - r.top)
    want = name.strip().casefold()
    best = None
    for c, depth in auto.WalkControl(auto.ControlFromHandle(top), maxDepth=30):
        nm = (c.Name or "").strip()
        if not nm:
            continue
        b = c.BoundingRectangle
        if b.right <= b.left or b.bottom <= b.top:
            continue
        f = nm.casefold()
        score = 3 if f == want else 2 if f.startswith(want) else 1 if want in f else 0
        # 짧은 이름(예: 'Y')은 똑같을 때만. 칸 채우기는 입력칸만
        # (2026-12-22: 'Y' 칸이 닫힌 뒤 '다시 실행 (Ctrl+Y)' 단추가 잡혀 눌림)
        if len(want) <= 2 and want.isascii() and score < 3:  # 한글 두 글자('확인')는 그대로
            continue
        if fields_only and c.ControlTypeName not in FIELDS:
            continue
        if not score:
            continue
        # 같은 이름이면 누를 수 있는 것(칸·목록·단추)을 고름. 라벨(Text)은 가장 나중
        # (2026-12-21: '작업' Text 라벨이 ComboBox 보다 먼저 잡혀 목록이 안 열림)
        kind = c.ControlTypeName
        if kind in INTERACTIVE:
            score += 0.5
        elif kind in ("TextControl", "GroupControl", "PaneControl", "CustomControl", "ImageControl"):
            score -= 0.25
        if best is None or score > best[0]:
            best = (score, nm, c.ControlTypeName, int(((b.left + b.right) / 2 - r.left) / w * 1000),
                    int(((b.top + b.bottom) / 2 - r.top) / h * 1000))
    return best


def _value(auto, top: int, name: str):
    want = name.strip().casefold()
    for c, depth in auto.WalkControl(auto.ControlFromHandle(top), maxDepth=30):
        if c.ControlTypeName in FIELDS and (c.Name or "").strip().casefold() == want:
            try:
                return c.GetValuePattern().Value or ""
            except Exception:  # noqa: BLE001
                return None
    return None


def ui_value(hwnd: int, name: str):
    """입력칸(이름이 똑같은 것)의 지금 값. 못 읽으면 None."""
    return ground._run(_value, hwnd, name, wait=10)


def same_value(want: str, got: str | None) -> bool | None:
    """채운 값과 읽은 값이 같은지. 숫자면 숫자로 ('6000' vs '6000 mm'). 판단 못 하면 None."""
    if got is None:
        return None
    import re
    nw, ng = re.findall(r"-?\d+(?:\.\d+)?", want.replace(",", "")), re.findall(r"-?\d+(?:\.\d+)?", got.replace(",", ""))
    if nw and ng:
        return abs(float(nw[0]) - float(ng[0])) < 1e-6
    return want.strip() == got.strip()


def ui_find(hwnd: int, name: str, fields_only: bool = False):
    """ui 목록의 이름으로 요소를 찾아 (x, y 0~1000, 실제 이름, 종류). 없으면 None.
    fields_only: 입력칸(Edit/ComboBox/Spinner)만 찾음 (set_ui)."""
    b = ground._run(_find, hwnd, name, fields_only, wait=15)
    return None if not b else (b[3], b[4], b[1], b[2])


def run_python(code: str, log=print) -> str:
    os.makedirs(WORK_DIR, exist_ok=True)
    path = os.path.join(WORK_DIR, f"run_{int(time.time() * 1000)}.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(code)
    log("  ▶ python:\n" + "\n".join("     " + l for l in code.splitlines()[:30]))
    t = time.time()
    try:
        p = subprocess.run([sys.executable, "-X", "utf8", path], cwd=WORK_DIR, capture_output=True,
                           timeout=PY_TIMEOUT_S, env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": os.pathsep.join(
                               x for x in (os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib"),  # plan_tools 등
                                           os.environ.get("PYTHONPATH", "")) if x)})
        out = p.stdout.decode("utf-8", "replace") + (("\n[stderr]\n" + p.stderr.decode("utf-8", "replace")) if p.stderr else "")
        out = out.strip() or "(no output)"
        if p.returncode:
            out += f"\n[exit code {p.returncode}]"
    except subprocess.TimeoutExpired:
        out = f"[stopped after {PY_TIMEOUT_S}s]"
    log(f"  ← {out[:300]}  ({time.time() - t:.1f}s)")
    return out


def open_thing(what: str, log=print) -> str:
    what = what.strip().strip('"')
    if not what:
        return "open needs an app or URL"
    log(f"  ▶ open {what}")
    if what.startswith(("http://", "https://", "www.")):
        webbrowser.open(what if what.startswith("http") else "https://" + what)
        return f"opened {what} in the browser"
    target = _resolve_app(what)
    if target is None:
        return (f"error: could not find an app called '{what}'. Use the exact program path "
                "(e.g. D:\\...\\app.exe), or check the Start menu name")
    if not _shell_open(target):
        return f"error: Windows could not start {target}"
    return f"started {target}"


def _shell_open(target: str) -> bool:
    """ShellExecuteEx with SEE_MASK_FLAG_NO_UI: a failure returns False instead of a
    blocking error dialog that would belong to our own process (and so be unclickable)."""
    import ctypes.wintypes as wt

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wt.HWND),
                    ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
                    ("lpDirectory", wt.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY),
                    ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE)]
    d = os.path.dirname(target) if os.path.isfile(target) else None
    sei = SEI(cbSize=ctypes.sizeof(SEI), fMask=0x400, lpVerb="open", lpFile=target,
              lpDirectory=d, nShow=1)  # 0x400 = SEE_MASK_FLAG_NO_UI
    return bool(ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)))


def _resolve_app(what: str):
    """A path, URL-ish or registered name passes through; otherwise look for a Start menu
    or Desktop shortcut whose name contains it (case-insensitive)."""
    if os.path.exists(what) or ":" in what or "\\" in what or "/" in what:
        return what
    import shutil
    if shutil.which(what) or shutil.which(what + ".exe"):
        return what
    key = what.lower().replace(" ", "")
    roots = [os.path.join(os.environ.get(v, ""), r"Microsoft\Windows\Start Menu\Programs")
             for v in ("APPDATA", "PROGRAMDATA")]
    roots += [os.path.join(os.path.expanduser("~"), "Desktop"), os.path.join(os.environ.get("PUBLIC", ""), "Desktop")]
    hits = []
    for r in roots:
        for dp, _dn, fn in os.walk(r):
            for f in fn:
                if f.lower().endswith((".lnk", ".url")) and key in f.lower().replace(" ", ""):
                    hits.append(os.path.join(dp, f))
    if hits:
        return min(hits, key=len)
    return None


VK_MOD = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12}
VK_KEY = {"enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "delete": 0x2E, "backspace": 0x08,
          "home": 0x24, "end": 0x23, "left": 0x25, "right": 0x27, "up": 0x26, "down": 0x28, "space": 0x20}


def key_combo(hwnd: int, combo: str) -> None:
    """ctrl+a 등. 창에 직접 신호 (가려져 있어도). 일부 앱은 무시할 수 있음."""
    import omni

    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    mods = [VK_MOD[p] for p in parts[:-1] if p in VK_MOD]
    k = parts[-1]
    vk = VK_KEY.get(k) or (ord(k.upper()) if len(k) == 1 else None)
    if vk is None:
        return
    target = omni._focus_widget(hwnd)
    for m in mods:
        u32.PostMessageW(target, 0x0100, m, 1)
    u32.PostMessageW(target, 0x0100, vk, 1)
    u32.PostMessageW(target, 0x0101, vk, 0xC0000001)
    for m in reversed(mods):
        u32.PostMessageW(target, 0x0101, m, 0xC0000001)
