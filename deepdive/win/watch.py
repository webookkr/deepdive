"""Tells the user's own keys and mouse from the ones DeepDive sends (Windows marks sent ones as injected).
- Esc twice within a second stops the work, whatever window is in front.
- idle() tells how long the user has not touched anything: DeepDive waits instead of fighting over the mouse."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time

u32 = ctypes.windll.user32
RESULT = ctypes.c_ssize_t
HOOK = ctypes.WINFUNCTYPE(RESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
ESC = 0x1B


class KEY(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSE(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class Watch:
    def __init__(self, on_stop):
        self.on_stop, self.last, self.ok, self._esc = on_stop, 0.0, False, 0.0
        self._k, self._m = HOOK(self._key), HOOK(self._mouse)  # must be kept, or the hooks die
        threading.Thread(target=self._loop, daemon=True).start()

    def idle(self) -> float:
        return time.time() - self.last

    def press(self, vk: int, now: float) -> None:
        self.last = now
        if vk != ESC:
            self._esc = 0.0
        elif now - self._esc < 1.0:
            self._esc = 0.0
            threading.Thread(target=self.on_stop, daemon=True).start()
        else:
            self._esc = now

    def _key(self, n, wp, lp):
        if n == 0 and wp in (0x0100, 0x0104):
            k = ctypes.cast(lp, ctypes.POINTER(KEY)).contents
            if not k.flags & 0x10:
                self.press(k.vkCode, time.time())
        return u32.CallNextHookEx(None, n, wp, lp)

    def _mouse(self, n, wp, lp):
        if n == 0 and not ctypes.cast(lp, ctypes.POINTER(MOUSE)).contents.flags & 0x1:
            self.last = time.time()
        return u32.CallNextHookEx(None, n, wp, lp)

    def _loop(self):
        u32.CallNextHookEx.argtypes, u32.CallNextHookEx.restype = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM], RESULT
        u32.SetWindowsHookExW.argtypes, u32.SetWindowsHookExW.restype = [ctypes.c_int, HOOK, ctypes.c_void_p, wt.DWORD], ctypes.c_void_p
        self.ok = bool(u32.SetWindowsHookExW(13, self._k, None, 0)) and bool(u32.SetWindowsHookExW(14, self._m, None, 0))
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
