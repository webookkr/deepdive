"""The real mouse and keyboard (SendInput). Before anything is sent: did the user press stop, and is the user using the mouse right now?"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time

from ..llm import Stopped
from ..web_hand import Trouble

u32 = ctypes.windll.user32
stop = lambda: False  # noqa: E731 set by the program
idle = lambda: 99.0  # noqa: E731 seconds since the user touched mouse or keyboard

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_WHEEL = 0x0002, 0x0004, 0x0800
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


u32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
MARK = 0x51D1  # marks what DeepDive sent


def polite(quiet: float = 0.8, most: float = 20) -> None:
    """Waits while the user is moving the mouse or typing. The user comes first."""
    end = time.time() + most
    while idle() < quiet:
        if stop():
            raise Stopped
        if time.time() > end:
            raise Trouble("the user is using the mouse or keyboard, so nothing was pressed. Try again")
        time.sleep(0.1)


def _send(*inputs: INPUT, always: bool = False):
    if stop() and not always:
        raise Stopped
    arr = (INPUT * len(inputs))(*inputs)
    u32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, data=0) -> INPUT:
    return INPUT(INPUT_MOUSE, _U(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, MARK)))


def _key(vk=0, scan=0, flags=0) -> INPUT:
    return INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(vk, scan, flags, 0, MARK)))


def front(hwnd: int) -> None:
    """Brings a window to the front."""
    if u32.GetForegroundWindow() == hwnd:  # it has the keyboard but another window may lie over it
        if not u32.GetWindowLongW(wt.HWND(hwnd), -20) & 8:
            for z in (-1, -2):
                u32.SetWindowPos(wt.HWND(hwnd), wt.HWND(z), 0, 0, 0, 0, 0x13)
        return
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
    _send(_key(0x12), _key(0x12, flags=KEYEVENTF_KEYUP))  # one Alt lifts the Windows rule against taking the front
    u32.SetForegroundWindow(hwnd)
    time.sleep(0.06)


def owner(hwnd: int) -> int:
    p = wt.DWORD()
    u32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(p))
    return p.value


def sure(hwnd: int) -> None:
    """The window in front must belong to the program meant, or the keys would go somewhere else."""
    polite()
    front(hwnd)
    for _ in range(10):
        now = u32.GetForegroundWindow()
        if now == hwnd or now and owner(now) == owner(hwnd):
            return
        time.sleep(0.05)
        front(hwnd)
    raise Trouble("the window could not be brought to the front, so no key was pressed")


def click(x: int, y: int, how: str = "") -> None:
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    a, b = (0x0008, 0x0010) if how == "right" else (0x0002, 0x0004)
    for _ in range(2 if how == "double" else 1):
        _send(_mouse(a), _mouse(b))
        time.sleep(0.05)


def _class() -> str:
    b = ctypes.create_unicode_buffer(128)
    u32.GetClassNameW(wt.HWND(u32.GetForegroundWindow()), b, 128)
    return b.value.lower()


def _hwp_breaks(text: str) -> bool:
    """한글 takes a sent letter whose low byte is 0x30 to 0x39 for a digit (참 CC38 becomes 8): such texts are pasted instead."""
    return any(ord(c) > 0xFF and 0x30 <= (ord(c) & 0xFF) <= 0x39 for c in text)


class _Clip:
    """Keeps what the user has on the clipboard and puts it back afterwards."""
    SKIP = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}  # handles, not blocks of memory

    def __init__(self):
        self.k = k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u = u = ctypes.WinDLL("user32", use_last_error=True)
        k.GlobalAlloc.restype = k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
        k.GlobalSize.restype = ctypes.c_size_t
        k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = k.GlobalSize.argtypes = [ctypes.c_void_p]
        u.GetClipboardData.restype = ctypes.c_void_p
        u.SetClipboardData.argtypes = [wt.UINT, ctypes.c_void_p]
        u.OpenClipboard.argtypes = [wt.HWND]

    def _open(self):
        for _ in range(40):
            if self.u.OpenClipboard(None):
                return
            time.sleep(0.025)
        raise OSError("the clipboard is in use")

    def save(self) -> list:
        out = []
        self._open()
        try:
            f = self.u.EnumClipboardFormats(0)
            while f:
                if f not in self.SKIP:
                    h = self.u.GetClipboardData(f)
                    n = self.k.GlobalSize(h) if h else 0
                    p = self.k.GlobalLock(h) if n else None
                    if p:
                        out.append((f, ctypes.string_at(p, n)))
                        self.k.GlobalUnlock(h)
                f = self.u.EnumClipboardFormats(f)
        finally:
            self.u.CloseClipboard()
        return out

    def put(self, items: list) -> None:
        self._open()
        try:
            self.u.EmptyClipboard()
            for f, data in items:
                h = self.k.GlobalAlloc(0x0002, max(1, len(data)))
                p = self.k.GlobalLock(h)
                ctypes.memmove(p, data, len(data))
                self.k.GlobalUnlock(h)
                self.u.SetClipboardData(f, h)
        finally:
            self.u.CloseClipboard()


def _paste_text(text: str) -> None:
    c = _Clip()
    old = c.save()
    hide = c.u.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")  # not into the clipboard history
    try:
        c.put([(13, (text.replace("\r", "").replace("\n", "\r\n") + "\0").encode("utf-16-le")), (hide, b"\0")])
        key("ctrl+v")
        time.sleep(0.35)  # until the program has read it
    finally:
        c.put(old)


def type_text(text: str) -> None:
    c = _class()
    if text and "hcell" in c or _hwp_breaks(text) and ("hwp" in c or "hshow" in c):  # 한셀 garbles the first letter typed into a cell
        return _paste_text(text)
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            _send(_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP))
            continue
        b = ch.encode("utf-16-le")
        for i in range(0, len(b), 2):  # letters outside the basic plane (emoji) go as two halves
            code = b[i] | b[i + 1] << 8
            _send(_key(0, code, KEYEVENTF_UNICODE), _key(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleep(0.004)
    return None


VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "backspace": 0x08, "escape": 0x1B, "esc": 0x1B,
      "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21,
      "pagedown": 0x22, "delete": 0x2E, "space": 0x20, "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
      "insert": 0x2D, "del": 0x2E, "pgup": 0x21, "pgdn": 0x22, **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def key(combo: str) -> bool:
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    vks = []
    for p in parts:
        if p in VK:
            vks.append(VK[p])
        elif len(p) == 1 and p.isascii() and p.isalnum():
            vks.append(ord(p.upper()))
        elif len(p) == 1:  # signs such as ] have another key number than letter number
            sc = u32.VkKeyScanW(ctypes.c_wchar(p)) & 0xFFFF
            if sc == 0xFFFF:
                return False
            if sc & 0x100 and 0x10 not in vks:
                vks.append(0x10)
            vks.append(sc & 0xFF)
        else:
            return False
    # without the "extended" mark arrows count as number pad keys and shift is lost
    ext = lambda v: 0x0001 if (0x21 <= v <= 0x28 or v in (0x2D, 0x2E, 0x5B)) else 0  # noqa: E731
    # with a scan code, and held for a moment: some programs look at the keyboard only now and then
    sc = lambda v: u32.MapVirtualKeyW(v, 0)  # noqa: E731
    _send(*[_key(v, sc(v), ext(v)) for v in vks])
    time.sleep(0.04)
    _send(*[_key(v, sc(v), ext(v) | KEYEVENTF_KEYUP) for v in reversed(vks)], always=True)  # let go also when stopped, or ctrl would stay down
    return True


def scroll(hwnd: int, where: str) -> None:
    r = wt.RECT()
    u32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    u32.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
    n = {"up": 3, "down": -3, "top": 60, "bottom": -60}.get(where, -3)
    for _ in range(abs(n)):
        _send(_mouse(MOUSEEVENTF_WHEEL, 120 if n > 0 else -120))
        time.sleep(0.01)


def drag(a, b) -> None:
    u32.SetCursorPos(int(a[0]), int(a[1]))
    _send(_mouse(MOUSEEVENTF_LEFTDOWN))
    try:
        time.sleep(0.08)
        for i in range(1, 31):
            u32.SetCursorPos(int(a[0] + (b[0] - a[0]) * i / 30), int(a[1] + (b[1] - a[1]) * i / 30))
            time.sleep(0.012)
        time.sleep(0.08)
    finally:
        _send(_mouse(MOUSEEVENTF_LEFTUP), always=True)
