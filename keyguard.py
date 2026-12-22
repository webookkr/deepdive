"""사용자의 진짜 키와 딥다이브가 보낸 키를 구분한다 (저수준 키보드 훅의 LLKHF_INJECTED).

- 딥다이브(SendInput)가 누른 키는 INJECTED 표시가 붙어 오므로 무시한다 → 에이전트가 esc 를 두 번 눌러도 스스로 멈추지 않는다.
- 사용자가 채팅창에 글을 쓰는 동안(ignore_when() 이 True)에는 사용자 키도 멈춤 신호로 보지 않는다
  (실사용 2026-12-21: 채팅·다른 창에 타자를 치자 라운드가 15초 만에 '멈춤 신호'로 끝남).
- 멈춤: 사용자가 실제로 Esc 를 1초 안에 두 번 (채팅창 밖에서).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time

WH_KEYBOARD_LL, WM_KEYDOWN, WM_SYSKEYDOWN = 13, 0x0100, 0x0104
LLKHF_INJECTED = 0x10
VK_ESCAPE = 0x1B


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
u32 = ctypes.windll.user32
u32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
u32.CallNextHookEx.restype = LRESULT
u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]
u32.SetWindowsHookExW.restype = ctypes.c_void_p


class KeyGuard:
    def __init__(self, on_double_esc=None, ignore_when=None, log=print):
        self.on_double_esc = on_double_esc
        self.ignore_when = ignore_when or (lambda: False)
        self.log = log
        self.last_physical = 0.0  # 사용자가 마지막으로 진짜 키를 누른 시각
        self.injected = 0  # 무시한 에이전트 키 수 (시험용)
        self.physical = 0
        self._esc_t = 0.0
        self._proc = HOOKPROC(self._hook)  # 참조를 쥐고 있어야 함 (GC 되면 훅이 죽음)
        threading.Thread(target=self._loop, daemon=True).start()

    def _hook(self, n, wp, lp):
        if n == 0 and wp in (WM_KEYDOWN, WM_SYSKEYDOWN):
            k = ctypes.cast(lp, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if k.flags & LLKHF_INJECTED:
                self.injected += 1
            else:
                self.physical += 1
                self.last_physical = time.time()
                if k.vkCode == VK_ESCAPE and not self._ignored():
                    now = time.time()
                    if now - self._esc_t < 1.0 and self.on_double_esc:
                        self._esc_t = 0.0
                        threading.Thread(target=self.on_double_esc, daemon=True).start()
                    else:
                        self._esc_t = now
        return u32.CallNextHookEx(None, n, wp, lp)

    def _ignored(self) -> bool:
        try:
            return bool(self.ignore_when())
        except Exception:  # noqa: BLE001
            return False

    def _loop(self):
        h = u32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        if not h:
            self.log("  ※ 키보드 훅을 걸지 못했어요 (Esc 두 번 멈춤 없음)")
            return
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
