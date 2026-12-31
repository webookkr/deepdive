"""Shows the scene over everything on Windows. The windows let presses through (only the pill takes them, for the stop button), never take the keyboard, and are left out of screen pictures."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import queue
import threading
import time

from PIL import Image

from ..scene import LAYERS, Scene

u32, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
P = ctypes.c_void_p
for f, res, args in ((u32.GetDC, P, [P]), (u32.ReleaseDC, ctypes.c_int, [P, P]), (gdi.CreateCompatibleDC, P, [P]), (gdi.SelectObject, P, [P, P]), (gdi.DeleteObject, wt.BOOL, [P]), (gdi.DeleteDC, wt.BOOL, [P]),
                     (gdi.CreateDIBSection, P, [P, P, wt.UINT, ctypes.POINTER(P), P, wt.DWORD]), (u32.SetWindowPos, wt.BOOL, [P, P, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]),
                     (u32.UpdateLayeredWindow, wt.BOOL, [P, P, P, P, P, P, wt.DWORD, P, wt.DWORD]), (u32.GetParent, P, [P]), (u32.GetWindowLongW, ctypes.c_long, [P, ctypes.c_int]), (u32.SetWindowLongW, ctypes.c_long, [P, ctypes.c_int, ctypes.c_long]),
                     (u32.ShowWindow, wt.BOOL, [P, ctypes.c_int]), (u32.SetWindowDisplayAffinity, wt.BOOL, [P, wt.DWORD]), (u32.SystemParametersInfoW, wt.BOOL, [wt.UINT, wt.UINT, P, wt.UINT])):
    f.restype, f.argtypes = res, args


class HEAD(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("w", wt.LONG), ("h", wt.LONG), ("planes", wt.WORD), ("bits", wt.WORD), ("rest", wt.DWORD * 6)]


class Layer:
    """One window with a transparency for every pixel."""

    def __init__(self, tk, root, press: bool = False):
        self.top = tk.Toplevel(root)
        self.top.overrideredirect(True)
        self.top.geometry("1x1+-100+-100")
        self.top.update_idletasks()
        self.h = u32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
        u32.SetWindowLongW(self.h, -20, u32.GetWindowLongW(self.h, -20) | 0x80000 | 0x80 | 0x08000000 | 0x8 | (0 if press else 0x20))
        if not os.environ.get("DEEPDIVE_SHOW_IN_CAPTURE"):  # set it to 1 to record a video with the pointers in it
            u32.SetWindowDisplayAffinity(self.h, 0x11)
        self.seen, self.last = False, None

    def show(self, im, x: int, y: int, alpha: float) -> None:
        if self.last == (id(im), x, y, alpha) and self.seen:
            return
        self.last, self.im = (id(im), x, y, alpha), im  # im is kept so that its id stays its own
        r, g, b, a = im.convert("RGBa").split()
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()
        dc = u32.GetDC(None)
        mem, bits = gdi.CreateCompatibleDC(dc), P()
        bmp = gdi.CreateDIBSection(mem, ctypes.byref(HEAD(40, im.width, -im.height, 1, 32)), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        old = gdi.SelectObject(mem, bmp)
        blend = (ctypes.c_ubyte * 4)(0, 0, max(0, min(255, int(255 * alpha))), 1)
        u32.UpdateLayeredWindow(self.h, dc, ctypes.byref(wt.POINT(x, y)), ctypes.byref(wt.SIZE(im.width, im.height)), mem, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(blend), 2)
        gdi.SelectObject(mem, old)
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(mem)
        u32.ReleaseDC(None, dc)
        if not self.seen:
            u32.ShowWindow(self.h, 4)
            self.seen = True
            u32.SetWindowPos(self.h, P(-1), 0, 0, 0, 0, 0x13)

    def hide(self) -> None:
        if self.seen:
            u32.ShowWindow(self.h, 0)
            self.seen = False


class Overlay:
    def __init__(self, on_stop, lang: str = "ko"):
        import tkinter as tk
        self.q: queue.Queue = queue.Queue()
        self.on_stop = on_stop
        self.root = tk.Tk()
        self.root.withdraw()
        w, h, area = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1), wt.RECT()
        u32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0)
        self.scene = Scene(w, h, lang, max(0, h - area.bottom))
        self.layers = {k: Layer(tk, self.root, k == "pill") for k in LAYERS}
        self.down, self.bad = False, 0
        self.root.after(100, self._tick)

    def event(self, kind: str, m: dict) -> None:
        """From any thread."""
        self.q.put((kind, m))

    def close(self) -> None:
        self.q.put(None)

    def _press(self) -> None:
        now = bool(u32.GetAsyncKeyState(1) & 0x8000)
        if now and not self.down and self.scene.stop:
            p = wt.POINT()
            u32.GetCursorPos(ctypes.byref(p))
            a, b, c, d = self.scene.stop
            if a <= p.x <= c and b <= p.y <= d:
                threading.Thread(target=self.on_stop, daemon=True).start()
        self.down = now

    def _tick(self) -> None:
        wait = 100
        try:
            now = time.time()
            while not self.q.empty():
                m = self.q.get_nowait()
                if m is None:
                    self.root.destroy()
                    return
                self.scene.recv(*m, now)
            self._press()
            got = {k: rest for k, *rest in self.scene.draw(now)}
            for k in LAYERS:
                self.layers[k].show(*got[k]) if k in got else self.layers[k].hide()
            wait = 16 if self.scene.moving else 80 if got else 150
        except Exception as e:  # noqa: BLE001 one bad picture must not end the show
            self.bad += 1
            if self.bad in (1, 100):
                print("overlay:", type(e).__name__, e, flush=True)
        self.root.after(wait, self._tick)

    def run(self) -> None:
        self.root.mainloop()
