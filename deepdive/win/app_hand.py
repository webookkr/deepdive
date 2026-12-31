"""The program hand: works ordinary Windows programs by numbers, with the same commands as the web hand.
The list comes from Windows itself (UI Automation), so no picture is needed. Where a program only draws (a slide, a page), the letters are read
from the picture on this computer. It decides nothing: it says what is there and does what it is told."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import threading
import time

from .. import files
from ..commands import lines_of, split, unquote
from ..web_hand import Trouble, jpeg, pages
from . import drive, launch, uia

u32 = ctypes.windll.user32
KIND = {50000: "button", 50002: "checkbox", 50003: "list", 50004: "field", 50005: "link", 50007: "item", 50011: "menu", 50013: "radio", 50015: "slider", 50016: "field", 50019: "tab", 50024: "tree", 50029: "row", 50030: "text area",
        50031: "button", 50001: "calendar", 50035: "column"}
NAME, TYPE, RECT, ENABLED, OFF, VALUE, TOGGLE, PICKED, OPEN, HELP, FOCUS, SECRET, AID, KEY = 30005, 30003, 30001, 30010, 30022, 30045, 30086, 30079, 30070, 30013, 30008, 30019, 30011, 30006
P_INVOKE, P_VALUE, P_OPEN, P_ITEM, P_TOGGLE, P_TEXT, P_SCROLL = 10000, 10002, 10005, 10010, 10015, 10014, 10017
TERMINAL = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow")
SAVEBOX = re.compile(r"저장|\bSave\b")
HANCOM = re.compile(r"- 한(글|셀|쇼)$|- (Hwp|HCell|HShow)$", re.I)


def title(h: int) -> str:
    b = ctypes.create_unicode_buffer(300)
    u32.GetWindowTextW(wt.HWND(h), b, 300)
    return b.value


def cls(h: int) -> str:
    b = ctypes.create_unicode_buffer(120)
    u32.GetClassNameW(wt.HWND(h), b, 120)
    return b.value


def pid(h: int) -> int:
    return drive.owner(h)


def process(h: int) -> str:
    """notepad.exe"""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    p = k.OpenProcess(0x1000, False, pid(h))
    if not p:
        return ""
    try:
        b, n = ctypes.create_unicode_buffer(600), wt.DWORD(600)
        return os.path.basename(b.value) if k.QueryFullProcessImageNameW(ctypes.c_void_p(p), 0, b, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(ctypes.c_void_p(p))


def over(x: int, y: int) -> int:
    """The window that would get a press at that place."""
    u32.WindowFromPoint.argtypes, u32.WindowFromPoint.restype = [wt.POINT], wt.HWND
    u32.GetAncestor.argtypes, u32.GetAncestor.restype = [wt.HWND, ctypes.c_uint], wt.HWND
    h = u32.WindowFromPoint(wt.POINT(int(x), int(y)))
    return u32.GetAncestor(h, 2) or h or 0


def lag(h: int) -> float:
    """How long the window takes to answer one word, in seconds."""
    out, t = ctypes.c_size_t(), time.time()
    for _ in range(4):
        u32.SendMessageTimeoutW(wt.HWND(h), 0, 0, 0, 2, 400, ctypes.byref(out))
    return (time.time() - t) / 4


def words_in(w: int) -> str:
    b, out = ctypes.create_unicode_buffer(600), ctypes.c_size_t()
    u32.SendMessageTimeoutW(wt.HWND(w), 0x000D, 600, b, 2, 900, ctypes.byref(out))
    return b.value


def row_name(words: list) -> str:
    """A line read from a picture, without the odd letters an icon is read as."""
    t = " ".join(words).split()
    while len(t) > 1 and not re.search(r"[가-힣A-Za-z0-9]{2}", t[0]):
        t.pop(0)
    return " ".join(t) if re.search(r"\w{2}", " ".join(t)) else ""


def windows() -> list:
    """Visible windows, front ones first."""
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def f(h, _):
        r, cloak = wt.RECT(), wt.DWORD()
        if u32.IsWindowVisible(wt.HWND(h)):
            u32.GetWindowRect(wt.HWND(h), ctypes.byref(r))
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(h), 14, ctypes.byref(cloak), 4)
            if not cloak.value and r.right - r.left > 8 and r.bottom - r.top > 8:
                out.append(h)
        return True

    u32.EnumWindows(f, 0)
    return out


def show_control() -> None:
    """Brings DeepDive's own page to the front."""
    from ..safety import BROWSER
    for h in windows():
        if re.match(r"(● )?DeepDive\b", title(h)) and process(h).lower() in BROWSER:
            drive.front(h)
            return


def rect(h: int) -> tuple:
    r = wt.RECT()
    u32.GetWindowRect(wt.HWND(h), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def shot(h: int):
    """Only that window as a picture, also when something lies over it."""
    from PIL import Image

    g, (x, y, x2, y2) = ctypes.windll.gdi32, rect(h)
    w, hh = x2 - x, y2 - y
    u32.GetWindowDC.restype = g.CreateCompatibleDC.restype = g.CreateCompatibleBitmap.restype = g.SelectObject.restype = ctypes.c_void_p
    dc = u32.GetWindowDC(wt.HWND(h))
    mem = g.CreateCompatibleDC(ctypes.c_void_p(dc))
    bmp = g.CreateCompatibleBitmap(ctypes.c_void_p(dc), w, hh)
    old = g.SelectObject(ctypes.c_void_p(mem), ctypes.c_void_p(bmp))
    try:
        if not u32.PrintWindow(wt.HWND(h), ctypes.c_void_p(mem), 2):
            return None
        head = (ctypes.c_uint32 * 10)(40, w, (-hh) & 0xFFFFFFFF, 1 | 32 << 16, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * hh * 4)
        g.SelectObject(ctypes.c_void_p(mem), ctypes.c_void_p(old))
        g.GetDIBits(ctypes.c_void_p(mem), ctypes.c_void_p(bmp), 0, hh, buf, head, 0)
        return Image.frombuffer("RGB", (w, hh), buf, "raw", "BGRX", 0, 1)
    finally:
        g.DeleteObject(ctypes.c_void_p(bmp))
        g.DeleteDC(ctypes.c_void_p(mem))
        u32.ReleaseDC(wt.HWND(h), ctypes.c_void_p(dc))


class App:
    name = "app"

    def __init__(self, stop=None, held: dict | None = None):
        self.top, self.ids, self.el, self.n = 0, {}, {}, 0
        self.stop = stop or (lambda: False)
        self.keep = held if held is not None else {}
        self.goal, self.since = "", 0.0  # the request, and when it began
        self.now: list = []  # places of the elements just seen
        self.texts: dict = {}  # window -> the words written in it
        self.focus = 0  # number of the focused element
        self.mine: set = set()  # windows started and fields written in this request

    def _nap(self, s: float) -> None:
        from ..llm import Stopped
        if self.stop():
            raise Stopped
        time.sleep(s)

    def fresh(self, goal: str) -> None:
        self.goal, self.since, self.mine = goal, time.time(), set()

    # ---- what the safety rules look at
    def _alive(self) -> bool:
        return bool(self.top and u32.IsWindow(wt.HWND(self.top)))

    def where(self) -> dict:
        if not self._alive():
            return {"hand": "app", "title": "", "process": ""}
        up = self._tops()[0]
        return {"hand": "app", "title": title(self.top) + (" | " + title(up) if up != self.top else ""), "process": process(self.top), "mine": self.top in self.mine}

    def place(self, n: str = "") -> tuple:
        """(x, y, (left, top, right, bottom)) on the screen: item n and the window being worked on."""
        x, y = self.el[int(n)]["xy"] if n and int(n) in self.el else (None, None)
        return x, y, tuple(rect(self.top)) if self.top else None

    def about(self, n: str = "") -> dict:
        if not self._alive():
            return {}
        up = self._tops()[0]
        around = (title(up) + " " + " ".join(self.texts.get(up, [])))[:400] if up != self.top or cls(up) == "#32770" else ""
        if not n and (now := uia.run(self._focused, wait=3)):  # keys go to what has the focus now, not when the list was made
            if around and now["kind"] != "button":
                now.update(kind="button", name="ok")
            return {**now, "around": around}
        o = self.el.get(int(n) if n else self.focus)
        if not o:
            return {"kind": "button", "name": "ok", "around": around} if around else {}
        if not n and around and o.get("k") != "button":  # Enter in a dialog presses its main button
            return {"kind": "button", "name": "ok", "around": around, "secret": o.get("secret", False)}
        return {"kind": o.get("k", ""), "name": o["n"], "secret": o.get("secret", False), "around": around, "values": []}

    @staticmethod
    def _focused(auto) -> dict:
        e = auto.uiautomation._AutomationClient.instance().IUIAutomation.GetFocusedElement()
        return {"kind": KIND.get(e.CurrentControlType, "field"), "name": " ".join((e.CurrentName or "").split())[:90], "secret": bool(e.CurrentIsPassword)}

    def onto(self, x: float, y: float) -> dict:
        """What stands at a place of the window (0 to 1000), as far as Windows knows."""
        if not self._alive():
            return {}
        a, b, c, d = rect(self.top)
        px, py = a + x * (c - a) / 1000, b + y * (d - b) / 1000
        hit = [o for o in self.el.values() if o["r"][0] <= px <= o["r"][0] + o["r"][2] and o["r"][1] <= py <= o["r"][1] + o["r"][3] and o.get("k")]
        o = min(hit, key=lambda o: o["r"][2] * o["r"][3], default=None)
        return {"kind": o["k"], "name": o["n"] if len(o["n"]) <= 40 else "", "around": ""} if o else {}

    # ---- looking
    def _tops(self) -> list:
        """The chosen window with the dialogs and menus of the same program, front ones first."""
        p = pid(self.top)
        return [h for h in windows() if h == self.top or pid(h) == p and (title(h) or cls(h) in ("#32768", "ComboLBox") or "Popup" in cls(h) or "Menu" in cls(h) or "Xaml" in cls(h))][:5] or [self.top]

    def _number(self, key) -> int:
        if key not in self.ids:
            self.n += 1
            self.ids[key] = self.n
        return self.ids[key]

    def _scan(self, auto, tops: list) -> list:
        c = auto.uiautomation._AutomationClient.instance().IUIAutomation
        q = c.CreateCacheRequest()
        for p in (NAME, TYPE, RECT, ENABLED, OFF, VALUE, TOGGLE, PICKED, OPEN, HELP, FOCUS, SECRET, AID, KEY):
            q.AddProperty(p)
        got, dup = [], set()
        self.focus = 0
        for h in tops:
            if h != tops[0] and not u32.IsWindowEnabled(wt.HWND(h)):  # locked until the window above it is answered; reading it can take very long
                continue
            if h == tops[0] and cls(h) == "#32770" and max(lag(h), lag(self.top)) > 0.03:  # a slow program: ask Windows for the few fields and buttons only
                if quick := self._quick(h):
                    got += quick
                    continue
            blank: dict = {}  # rows without a name: (left, width) -> [(place in got, key, rect)]
            a = c.ElementFromHandle(h).FindAllBuildCache(4, c.ControlViewCondition, q)
            label = ""
            for i in range(min(a.Length, 2500)):
                e = a.GetElement(i)
                g = lambda p: e.GetCachedPropertyValue(p)  # noqa: E731,B023
                t = g(TYPE)
                nm = re.sub(r"\s+", " ", str(g(NAME) or "")).strip()
                if t == 50020:  # plain text: it names the nameless field after it
                    label = nm or label
                    if nm:
                        got.append({"k": "text", "n": nm, "h": h})
                    continue
                k, r = KIND.get(t), g(RECT)
                if t in (50025, 50026, 50007, 50024, 50029) and not nm and not g(HELP) and r and 14 <= r[3] <= 48 and r[2] >= 80 and not g(OFF):
                    blank.setdefault((int(r[0]), int(r[2])), []).append((len(got), tuple(e.GetRuntimeId() or ()) or (h, i), tuple(int(x) for x in r)))
                    continue
                if not k or not r or r[2] <= 1 or r[3] <= 1:
                    continue
                if t == 50030 and not nm:
                    nm = "document text"
                if not nm:
                    nm = (label + " (text beside it)") if label and k in ("field", "list", "checkbox") else str(g(HELP) or g(AID) or "")
                    if not nm:
                        continue
                st = []
                if not g(ENABLED):
                    st.append("disabled")
                if t in (50002, 50000) and g(TOGGLE) == 1:
                    st.append("checked" if t == 50002 else "pressed")
                if t in (50007, 50013, 50019, 50024, 50029) and g(PICKED) is True:
                    st.append("selected")
                if t in (50011, 50003, 50024) and g(OPEN) == 1:
                    st.append("open")
                if g(FOCUS):
                    st.append("focus")
                v = str(g(VALUE) or "") if k in ("field", "list", "text area", "slider") else ""
                rid = tuple(e.GetRuntimeId() or ()) or (h, i)
                if rid in dup:  # an open menu shows up twice
                    continue
                dup.add(rid)
                n, secret = self._number(rid), bool(g(SECRET))
                self.el[n] = {"e": e, "h": h, "t": t, "n": nm, "k": k, "secret": secret, "r": tuple(int(x) for x in r)}
                if g(FOCUS):
                    self.focus = n
                got.append({"id": n, "k": k, "n": nm[:90], "v": ("****" if v else "") if secret else v.replace("\r", "").replace("\n", " ⏎ ")[:120], "st": st, "off": bool(g(OFF)), "key": str(g(KEY) or ""), "h": h})
                label = ""
            for at, o in sorted(self._rows(h, blank), key=lambda x: (-x[0], -x[1]["id"])):
                got.insert(at, o)
        self.texts = {h: [o["n"] for o in got if o["h"] == h and o["k"] == "text"] for h in tops}
        return got

    def _quick(self, h: int) -> list:
        """Fields, lists and buttons of a dialog by their window names only."""
        kids, out, label = [], [], ""

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(w, _):
            kids.append(w)
            return True

        u32.EnumChildWindows(wt.HWND(h), each, 0)
        u32.GetParent.restype, u32.GetParent.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        has_edit = {u32.GetParent(w) for w in kids if cls(w) == "Edit"}
        for w in kids:
            c = cls(w)
            if not u32.IsWindowVisible(ctypes.c_void_p(w)) or c not in ("Edit", "ComboBox", "Button", "Static") or w in has_edit:
                continue
            x, y, x2, y2 = rect(w)
            if x2 - x < 2 or y2 - y < 2:
                continue
            u32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            secret = c == "Edit" and bool(u32.GetWindowLongW(ctypes.c_void_p(w), -16) & 0x20)
            text = "" if secret else words_in(w)
            if c == "Static":
                label = text or label
                if text:
                    out.append({"k": "text", "n": text, "h": h})
                continue
            t, k = {"Edit": (50004, "field"), "ComboBox": (50003, "list"), "Button": (50000, "button")}[c]
            nm = text if c == "Button" else "파일 형식 / file type" if c == "ComboBox" and "*." in text else label
            label = ""
            if not nm:
                continue
            n = self._number(("win", w))
            self.el[n] = {"e": None, "w": w, "h": h, "t": t, "n": nm, "k": k, "secret": secret, "r": (x, y, x2 - x, y2 - y), "xy": ((x + x2) // 2, (y + y2) // 2)}
            on = bool(u32.IsWindowEnabled(ctypes.c_void_p(w)))
            out.append({"id": n, "k": k, "n": nm[:90], "v": "" if c == "Button" else text[:120], "st": [] if on else ["disabled"], "off": False, "key": "", "h": h})
        return out

    def _rows(self, h: int, blank: dict) -> list:
        """Three or more nameless rows in line are a list: their words are read from the picture."""
        sets = [v for v in blank.values() if len({o[2][1] for o in v}) >= 3][:3]
        if not sets:
            return []
        from . import picread

        img, box, out = shot(h), rect(h), []
        for v in sets if img else []:
            x, y = v[0][2][0], min(o[2][1] for o in v)
            c = img.crop((x - box[0], y - box[1], x + v[0][2][2] - box[0], max(o[2][1] + o[2][3] for o in v) - box[1]))
            read = picread.lines(c.resize((c.width * 2, c.height * 2)))
            for at, rid, r in v:
                nm = row_name([s for _, s in sorted((x1, s) for s, x1, y1, x2, y2 in read if r[1] <= y + (y1 + y2) / 4 < r[1] + r[3])])
                if nm:
                    n = self._number(rid)
                    self.el[n] = {"e": None, "h": h, "t": 0, "n": nm, "k": "item", "r": r, "xy": (r[0] + r[2] // 2, r[1] + r[3] // 2)}
                    out.append((at, {"id": n, "k": "item", "n": nm[:90], "v": "", "st": [], "off": False, "key": "", "h": h}))
        return out

    def _canvas(self):
        """A large drawn place (a slide, a page): more than a sixth of the window without elements in it. (window, left, top, right, bottom)"""
        a, b, c, d = rect(self.top)
        size, best = (c - a) * (d - b), []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(h, _):
            if u32.IsWindowVisible(ctypes.c_void_p(h)):
                r = rect(h)
                if (r[2] - r[0]) * (r[3] - r[1]) > size / 6:
                    best.append(((r[2] - r[0]) * (r[3] - r[1]), h, *r))
            return True
        u32.EnumChildWindows(wt.HWND(self.top), each, None)
        for _, h, x, y, x2, y2 in sorted(best):
            inside = [o for o in self.now if x <= o[0] + o[2] / 2 <= x2 and y <= o[1] + o[3] / 2 <= y2 and o[2] > 1]
            if len(inside) <= 3 and not any(o[2] * o[3] > (x2 - x) * (y2 - y) / 2 for o in inside):
                return h, x, y, x2, y2
        return None

    def _pictext(self) -> list:
        c = self._canvas()
        if not c:
            return []
        from . import picread

        img, out = shot(c[0]), []
        for s, x, y, x2, y2 in picread.lines(img) if img else []:
            if len(re.sub(r"\W", "", s)) < 2:
                continue
            x, y, x2, y2 = c[1] + x, c[2] + y, c[1] + x2, c[2] + y2
            n = self._number(("pic", self.top, x // 12, y // 12, s))
            self.el[n] = {"e": None, "h": self.top, "t": 0, "n": s, "k": "", "r": (x, y, x2 - x, y2 - y), "xy": ((x + x2) // 2, (y + y2) // 2)}
            out.append(f"[{n}] {s[:60]}")
        return out[:30]

    def view(self, find: str = "", most: int = 110) -> str:
        if not self._alive():
            return "No window is chosen (app words, or launch name)\n" + self.apps()
        tops = self._tops()
        got = uia.run(self._scan, tops, wait=20)
        if got is None:  # elements vanish while a new window opens
            self._nap(1)
            tops = self._tops()
            got = uia.run(self._scan, tops, wait=20)
        if got is None:
            return "This program does not tell what is in its window (only a picture could show it: look)"
        L, words = [], find.lower().split()
        for h in tops:
            items = [o for o in got if o["h"] == h and o["k"] != "text"]
            if words:
                items = [o for o in items if all(w in f"{o['n']} {o['v']} {o['k']}".lower() for w in words)] or items
            mine = title(h) or {"#32768": "(menu)"}.get(cls(h), "(small window)")
            L.append(("■ " if h == self.top else "▲ in front of it: ") + mine)
            if h == self.top and (f := files.not_yet(self.goal, mine)):
                L.append(f"  (this window does not show the file asked for, {f}: open that file first)")
            text = [o["n"] for o in got if o["h"] == h and o["k"] == "text"]
            if h != tops[0] and not u32.IsWindowEnabled(wt.HWND(h)):
                L.append("  (locked until the window in front is answered)")
            if text and (h != self.top or len(text) <= 12):
                L.append("  text: " + " / ".join(text)[:600])
            items.sort(key=lambda o: o["off"])
            for o in items[:most]:
                L.append(f"[{o['id']}] {o['k']} {o['n']}" + (f" = '{o['v']}'" if o["v"] else " (empty)" if o["k"] == "field" else "") + (f" ({', '.join(o['st'])})" if o["st"] else "") + (f" <{o['key']}>" if o["key"] else "") + (" ↓" if o["off"] else ""))
            if len(items) > most:
                L.append(f"... {len(items) - most} more (see <words> narrows the list)")
        if len(tops) == 1 and not words:
            self.now = [self.el[o["id"]]["r"] for o in got if o.get("id") in self.el and not o["off"]]
            if pic := self._pictext():
                L[1:1] = ["Words in the drawing (read from the picture, a letter or two may be wrong; click N presses there): " + " / ".join(pic)]
        if sum(1 for x in L if x.startswith("[")) < 3:
            L.append("(almost nothing here has a name: this program may only be usable through pictures: look)")
        return "\n".join(L)

    def apps(self) -> str:
        from ..safety import BROWSER, WINDOW
        return "Open windows: " + (" | ".join(dict.fromkeys(title(h)[:60] for h in windows() if title(h) and cls(h) not in ("Progman", "Shell_TrayWnd") and pid(h) != os.getpid() and not WINDOW.search(title(h)) and process(h).lower() not in BROWSER)) or "none")

    # ---- saving
    def _saver_now(self) -> dict:
        self.view()
        got, up = {}, self._tops()[0]
        for i, o in self.el.items():
            if o["h"] != up:
                continue
            n = o["n"].replace(" ", "")
            if o["t"] == 50004 and re.match(r"파일이름|Filename", n, re.I):
                got["name"] = i
            elif o["t"] == 50003 and re.match(r"파일형식|Saveastype", n, re.I):
                got["kind"] = i
            elif o["t"] in (50000, 50031) and re.match(r"저장(\(|$)|Save(\(|$)", n):
                got["ok"] = i
        return got if "name" in got and "ok" in got else {}

    def _saver(self, wait: float = 2.0) -> dict:
        """The parts of an open save window: name, kind, ok. {} when none is open."""
        if self._tops()[0] == self.top and cls(self.top) != "#32770":
            return {}
        end = time.time() + wait
        while True:
            got = self._saver_now()
            if got or time.time() > end:
                return got
            self._nap(0.2)

    def save(self, path: str) -> str:
        """'Save as' from start to end: open the window, file type, name, save, and look at the file."""
        path = path.strip().strip('"')
        ext = os.path.splitext(path)[1].lower()
        if not re.match(r"[A-Za-z]:\\", path) or not ext:
            raise Trouble("save needs the full path with the ending, for example D:\\folder\\name.hwp")
        if not os.path.isdir(os.path.dirname(path)):
            raise Trouble(f"there is no such folder: {os.path.dirname(path)}")
        if os.path.exists(path):
            raise Trouble(f"there is already a file of that name, nothing is overwritten: {files.saved(path, self.since)}. If the open document is that file: key ctrl+s")
        at = self._saver(0.3)
        for c in ("alt+v", "esc", "alt+v") if HANCOM.search(title(self.top)) else ("ctrl+shift+s", "f12"):
            if at:
                break
            self.do(f"key {c}")
            at = self._saver() if c != "esc" else {}
        if not at:
            raise Trouble("the save window did not open: choose 'Save as' in the menu, then save again")
        if "kind" in at:
            now = uia.run(self._value, at["kind"], None, wait=8)
            if now and files.clash(path, str(now[1] or "")):
                self.do(f"click {at['kind']}")
                self._nap(0.4)
                self.view()
                up = self._tops()[0]
                kinds = [o["n"].lower() for i, o in sorted(self.el.items()) if o["t"] == 50007 and "*." in o["n"] and o["h"] == up]
                hit = [i for i, n in enumerate(kinds) if re.search(r"\*" + re.escape(ext) + r"\b", n)]
                if not hit:
                    drive.key("esc")
                    raise Trouble(f"this program cannot save as {ext}")
                for c in ["home"] + ["down"] * hit[0] + ["enter"]:
                    drive.key(c)
                    time.sleep(0.03)
                self._nap(0.3)
                at = self._saver()
                if not at:
                    raise Trouble("the save window closed while choosing the file type: save again")
        self.do(f"type {at['name']} {path}")
        self.do(f"click {at['ok']}")
        end = time.time() + 6
        while time.time() < end and not os.path.isfile(path):
            self._nap(0.15)
        if not os.path.isfile(path):
            raise Trouble(f"Save was pressed, but {files.saved(path)}. Look at the window in front and answer it")
        self._nap(0.3)
        return files.report(path, self.since)

    def _astray(self) -> None:
        """Stops a save under another name than the request gives."""
        want = files.wanted(self.goal)
        up = self._tops()[0]
        if not want or up == self.top or not SAVEBOX.search(title(up)):
            return
        k = self._saver().get("name")
        if not k:
            return
        now = None
        for _ in range(8):
            now = uia.run(self._value, k, None, wait=8)
            if now and str(now[1] or "").strip():
                break
            self._nap(0.15)
        base = lambda p: re.split(r"[\\/]", str(p or "").strip())[-1].lower()  # noqa: E731
        if now and base(now[1]) not in [base(p) for p in want]:
            raise Trouble(f"the name in the save window is '{str(now[1])[:60]}', not the one asked for: save {want[0]}")

    # ---- starting
    def _start(self, what: str) -> int:
        before = set(windows())
        launch.start(what)
        fresh = lambda: [h for h in windows() if h not in before and title(h) and pid(h) != os.getpid()]  # noqa: E731
        hit, end = [], time.time() + 15
        while time.time() < end and not hit:
            self._nap(0.2)
            if hit := fresh():  # not the picture some programs show while they start
                self._nap(0.8)
                hit = [h for h in hit if u32.IsWindow(wt.HWND(h)) and u32.IsWindowVisible(wt.HWND(h))]
        if not hit:
            raise Trouble(f"'{what}' was started but no new window came. {self.apps()}")
        return hit[0]

    # ---- doing (in the UI Automation thread)
    def _pat(self, auto, e, pid_, face):
        core = auto.uiautomation._AutomationClient.instance().UIAutomationCore
        p = e.GetCurrentPattern(pid_)
        return p.QueryInterface(getattr(core, face)) if p else None

    def _press(self, auto, n: int, how: str) -> str:
        """Lets the program do it itself. '' = done, 'real' = the mouse is needed."""
        o = self.el[n]
        e, t = o["e"], o["t"]
        if e is None:
            return "real"
        if not e.CurrentIsEnabled:
            return "off"
        try:
            s = self._pat(auto, e, P_SCROLL, "IUIAutomationScrollItemPattern")
            if s and e.CurrentIsOffscreen:
                s.ScrollIntoView()
        except Exception:  # noqa: BLE001
            pass
        if how:
            return "real"
        order = {50002: ["toggle"], 50013: ["item"], 50019: ["item"], 50007: ["item"], 50024: ["item"], 50029: ["item"], 50011: ["open"], 50003: ["open"]}.get(t, ["real"])  # a button that opens a dialog would block this thread: pressed with the mouse
        for w in order:
            try:
                if w == "toggle" and (p := self._pat(auto, e, P_TOGGLE, "IUIAutomationTogglePattern")):
                    p.Toggle()
                    return ""
                if w == "item" and (p := self._pat(auto, e, P_ITEM, "IUIAutomationSelectionItemPattern")):
                    p.Select()
                    return ""
                if w == "open" and (p := self._pat(auto, e, P_OPEN, "IUIAutomationExpandCollapsePattern")) and p.CurrentExpandCollapseState != 3:
                    p.Collapse() if p.CurrentExpandCollapseState == 1 else p.Expand()
                    return ""
            except Exception:  # noqa: BLE001
                continue
        return "real"

    def _value(self, auto, n: int, text):
        """Sets a value (text) or reads it (None): (worked, value now)."""
        o = self.el[n]
        if o.get("secret") and text is None:
            return False, None
        if "w" in o:
            return text is None, words_in(o["w"])
        e = o["e"]
        if e is None:
            return False, None
        try:
            p = self._pat(auto, e, P_VALUE, "IUIAutomationValuePattern")
        except Exception:  # noqa: BLE001
            p = None
        if text is not None:
            if p and not p.CurrentIsReadOnly:
                try:
                    p.SetValue(text)
                    time.sleep(0.05)
                    return True, None if o.get("secret") else p.CurrentValue
                except Exception:  # noqa: BLE001
                    pass
            return False, None
        try:
            if p:
                return True, p.CurrentValue
            d = self._pat(auto, e, P_TEXT, "IUIAutomationTextPattern")
            return (True, d.DocumentRange.GetText(20000)) if d else (False, None)
        except Exception:  # noqa: BLE001
            return False, None

    def _spot(self, auto, n: int):
        if self.el[n]["e"] is None:
            return self.el[n]["xy"]
        r = self.el[n]["e"].CurrentBoundingRectangle
        return ((r.left + r.right) // 2, (r.top + r.bottom) // 2) if r.right > r.left else None

    def _inner(self, k: int) -> int:
        """A list one can write in shows up as a list and a field of the same name: use the field."""
        o = self.el[k]
        if o["t"] != 50003:
            return k
        x, y, w, h = o["r"]
        for i, c in self.el.items():
            if c["t"] == 50004 and c["h"] == o["h"] and c["n"] == o["n"] and x <= c["r"][0] and y <= c["r"][1] and c["r"][0] + c["r"][2] <= x + w and c["r"][1] + c["r"][3] <= y + h:
                return i
        return k

    def _need(self, n: str) -> int:
        if not n.isdigit() or int(n) not in self.el:
            raise Trouble(f"there is no number [{n}]: look at the list again")
        return int(n)

    def _hit(self, h: int, xy, how: str = "") -> None:
        """A real press, only if that window is really what lies there."""
        drive.sure(h)
        hid = []
        try:
            for _ in range(4):
                on = over(*xy)
                if pid(on) == pid(h):
                    break
                if pid(on) == os.getpid():  # DeepDive's own frame: out of the way for a moment
                    u32.ShowWindow(wt.HWND(on), 0)
                    hid.append(on)
                else:
                    drive.front(h)
                self._nap(0.12)
            else:
                raise Trouble(f"another window lies over that place: '{title(on)[:40]}'")
            drive.click(*xy, how)
        finally:
            for w in hid:
                u32.ShowWindow(wt.HWND(w), 8)

    def _real_click(self, n: int, how: str = "") -> None:
        xy = uia.run(self._spot, n, wait=5)
        if not xy:
            raise Trouble(f"[{n}] is not on the screen")
        self._hit(self.el[n]["h"], xy, how)

    def do(self, line: str) -> str:
        head, rest = split(line)
        if head in ("type", "add"):
            def one(m):
                if m[1] not in self.keep:
                    raise Trouble(f"nothing was taken under the name {{{m[1]}}}")
                return self.keep[m[1]]
            rest = re.sub(r"\{(\w+)\}", one, rest)
        if head == "read" and (m := re.fullmatch(r"\{(\w+)\}\s*(.*)", rest)):
            if m[1] not in self.keep:
                raise Trouble(f"nothing was taken under the name {{{m[1]}}}. There is: {', '.join(self.keep) or 'nothing'}")
            return pages(self.keep[m[1]], m[1], m[2])
        if head == "file":
            return files.report(rest.strip('"'), self.since)
        if head == "app" and not rest:
            return self.apps()
        if head == "app":
            hit = [h for h in windows() if rest.lower() in title(h).lower() and cls(h) not in ("Progman", "Shell_TrayWnd") and pid(h) != os.getpid()]
            if not hit:
                raise Trouble(f"no window '{rest}'. {self.apps()}")
            self.top = hit[0]
            drive.sure(self.top)
            return ""
        if head == "launch":
            self.top = self._start(rest)
            self.mine.add(self.top)
            drive.sure(self.top)
            return ""
        if not self._alive():
            raise Trouble("no window is chosen: app words or launch name first")
        if head == "save":
            return self.save(rest)
        if head == "see":
            return self.view(rest)
        if head in ("read", "take"):
            return self._read(head, rest)
        n, _, arg = rest.partition(" ")
        if head in ("type", "add", "key") and cls(self.top) in TERMINAL:
            raise Trouble("nothing is written into a command window: use the menus and fields of the program")
        if head == "type" and not n.isdigit():  # without a number: where the cursor is (cells and pages have none)
            drive.sure(self._tops()[0])
            drive.type_text(lines_of(unquote(rest)))
            self._nap(0.15)
        elif head == "click":
            self._click(self._need(n), arg.strip())
        elif head == "tap":
            m = re.match(r"(\d{1,4})[\s,]+(\d{1,4})\b\s*(double|right)?", rest)
            if not m or max(int(m[1]), int(m[2])) > 1000:
                raise Trouble("write: tap x y (0 to 1000) name")
            a, b, c, d = rect(self.top)
            self._hit(self._tops()[0], (a + int(m[1]) * (c - a) // 1000, b + int(m[2]) * (d - b) // 1000), m[3] or "")
        elif head in ("type", "add"):
            self._type(head, self._inner(self._need(n)), arg)
        elif head == "pick":
            self._pick(self._need(n), unquote(arg.strip()))
        elif head == "key":
            self._keys(rest)
        elif head == "scroll":
            if rest.isdigit():
                uia.run(self._press, self._need(rest), "x", wait=5)
            else:
                drive.polite()
                drive.scroll(self.top, rest or "down")
        elif head == "drag":
            b = rest.split()
            p, q = (uia.run(self._spot, self._need(x), wait=5) for x in b[:2])
            if not p or not q:
                raise Trouble("one of the two is not on the screen")
            drive.sure(self._tops()[0])
            drive.drag(p, q)
        elif head == "wait" and re.fullmatch(r"\d+(\.\d+)?", rest):
            end = time.time() + min(10.0, float(rest))
            while time.time() < end:
                self._nap(0.1)
        elif head == "wait":
            end = time.time() + 15
            while rest.lower() not in self.view().lower():
                if time.time() > end:
                    raise Trouble(f"'{rest}' did not appear within 15 seconds")
                self._nap(0.4)
        else:
            raise Trouble(f"unknown command here: {head}")
        time.sleep(0.08)
        return ""

    def _read(self, head: str, rest: str) -> str:
        m = re.fullmatch(r"(?:(\d+)\s+)?as\s+\{?(\w+)\}?", rest) if head == "take" else None
        if head == "take" and not m:
            raise Trouble("write: take N as name")
        got = uia.run(self._scan, self._tops(), wait=20) or []
        out = [o["n"] for o in got if o["k"] == "text"] if not (m and m[1]) else []
        for o in got:
            if m and m[1] and o.get("id") != int(m[1]):
                continue
            if o["k"] in ("text area", "field"):
                r = uia.run(self._value, o["id"], None, wait=8)
                if r and r[0] and r[1]:
                    out.append(str(r[1]) if m else f"[{o['id']}] {o['n']}: {r[1]}")
            elif o["k"] in ("row", "item"):
                out.append(o["n"])
        t = "\n".join(out)
        if m:
            if len(t) < 2:
                raise Trouble("no text there")
            self.keep[m[2]] = t
            return f"{{{m[2]}}} now holds {len(t)} characters: '{t[:140]}' … '{t[-80:]}'"
        if rest:
            t = "\n".join(x for x in t.splitlines() if rest.lower() in x.lower()) or "(those words are not in the window)"
        return t[:9000] or "(no text to read)"

    def _click(self, k: int, how: str) -> None:
        o = self.el[k]
        if o["t"] in (50000, 50031) and re.match(r"저장|Save", o["n"]):
            self._astray()
        done: list = []
        th = threading.Thread(target=lambda: done.append(uia.run(self._press, k, how, wait=3)), daemon=True)
        th.start()
        th.join(3)
        if done and done[0] == "off":
            raise Trouble(f"[{k}] cannot be used now (switched off)")
        if done and done[0] == "real":
            self._real_click(k, how)
        if o["t"] == 50007 and how != "double" and o["h"] != self.top:  # a choice in an open small list: confirm it if the list is still open
            self._nap(0.25)
            up = self._tops()[:1]
            if up and up[0] == o["h"] and not title(up[0]):
                drive.key("enter")
                self._nap(0.2)

    def _pick(self, k: int, want: str) -> None:
        if self.el[k]["t"] == 50007 and (not want or want in self.el[k]["n"]):
            return self._click(k, "")
        self._click(k, "")
        self._nap(0.25)
        if not want:
            return None
        got = uia.run(self._scan, self._tops(), wait=20) or []
        hit = [o for o in got if o["k"] == "item" and o["n"] == want] or [o for o in got if o["k"] == "item" and want in o["n"]]
        if not hit:
            raise Trouble(f"the list has no '{want}': " + ", ".join(o["n"] for o in got if o["k"] == "item")[:300])
        return self._click(hit[0]["id"], "")

    def _type(self, head: str, k: int, arg: str) -> None:
        text, o = unquote(arg), self.el[k]
        if o["e"] is None and "w" not in o:  # words in a drawing: press there and write at the cursor
            self._real_click(k)
            self._nap(0.3)
            drive.sure(self._tops()[0])
            drive.type_text(lines_of(text))
            return
        text, up = lines_of(text), self._tops()[0]
        asks = cls(up) == "#32770" or bool(SAVEBOX.search(title(up)))
        if asks and files.SCRIPT.search(text.strip()):
            raise Trouble("nothing is saved as a program or script file")
        if head == "type" and self.top not in self.mine and k not in self.mine and cls(up) != "#32770" and o["r"][3] > 150:
            was = uia.run(self._value, k, None, wait=8)  # a large field may hold the user's writing
            if was and str(was[1] or "").strip():
                raise Trouble(f"[{k}] already holds text in a window that was open before. launch a new window for new writing, or use add")
        if asks and head == "type":
            for i, x in list(self.el.items()):
                if re.search(r"형식|as type", x["n"], re.I) and x["t"] == 50003 and x["h"] == o["h"]:
                    kind = uia.run(self._value, i, None, wait=8)
                    if kind and files.clash(text, str(kind[1] or "")):
                        raise Trouble(f"the file type is '{kind[1]}' and does not fit the name. Use: save <full path>")
        self.mine.add(k)
        if head == "add":
            was = uia.run(self._value, k, None, wait=8)
            text = (str(was[1]) if was and was[1] else "") + text
        dialog = any(cls(h) == "#32770" for h in self._tops() if h != self.top)  # there a set value is not taken over: really typed
        r = None if dialog else uia.run(self._value, k, text, wait=8)
        if not r or not r[0]:
            self._real_click(k)
            self._nap(0.1)
            drive.sure(self._tops()[0])
            drive.key("ctrl+a")
            drive.type_text(text)
            self._nap(0.15)
            r = uia.run(self._value, k, None, wait=8)
            bare = lambda s: re.sub(r"[\s\u200b-\u200f\u202a-\u202e]", "", str(s))  # noqa: E731
            if r and r[1] is not None and o["r"][3] < 60 and bare(r[1]) != bare(text):  # ctrl+a does nothing in some one-line fields
                for c in ("end", "shift+home", "delete"):
                    drive.key(c)
                    time.sleep(0.05)
                drive.type_text(text)
                self._nap(0.15)
                r = uia.run(self._value, k, None, wait=8)
        if r and r[1] is not None and re.sub(r"\s", "", text) not in re.sub(r"\s", "", str(r[1])):
            raise Trouble(f"the text did not go into [{k}] as it is: it now holds '{str(r[1])[:80]}'")

    def _keys(self, rest: str) -> None:
        if re.search(r"(^|\s)(enter|return|alt\+s)(\s|$)", rest, re.I):
            self._astray()
        was = self._tops()
        drive.sure(was[0])
        for c in rest.split():
            if not drive.key(c):
                raise Trouble(f"unknown key: {c}")
            self._nap(0.06)
        if re.search(r"(^|\s)((ctrl\+(shift\+)?[sopn])|alt\+\w|f12)(\s|$)", rest, re.I):  # these open a window, sometimes late
            end = time.time() + (4.0 if re.search(r"ctrl\+shift\+s|ctrl\+o|f12", rest, re.I) or "alt+v" in rest.lower() and HANCOM.search(title(self.top)) else 1.5)
            while time.time() < end and self._tops() == was:
                self._nap(0.1)
            if self._tops() != was:
                self._nap(0.4)

    # ---- a picture for models that take one
    def shot(self, box=()) -> bytes:
        if not self._alive():
            raise Trouble("no window is chosen: app words or launch name first")
        if u32.IsIconic(wt.HWND(self.top)):
            drive.sure(self.top)
        self.view()
        x, y, _, _ = rect(self.top)
        im = shot(self.top)
        if im is None or max(b for _, b in im.resize((32, 18)).getextrema()) <= 8:
            raise Trouble("this window gives no picture")
        for h in reversed([h for h in self._tops() if h != self.top]):
            q = shot(h)
            if q is not None:
                a = rect(h)
                im.paste(q, (a[0] - x, a[1] - y))
        up = self._tops()[0]
        marks = [(n, o["r"][0] - x, o["r"][1] - y, o["r"][0] + o["r"][2] - x, o["r"][1] + o["r"][3] - y) for n, o in self.el.items() if o["h"] in (up, self.top) and o["t"] not in (0, 50030)]
        return jpeg(im, marks[-120:], box, 1400)
