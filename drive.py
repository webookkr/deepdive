"""실제 마우스·키보드로 조작 (Freefall 의 Drive 모드). 동반자와 같은 곡선으로 진짜 커서가 날아가 누른다.

- 누르기 전에 대상 창을 맨 앞으로 (윈도우는 남의 창을 앞으로 못 가져오게 막아서 Alt 를 한 번 눌러 풂)
- 커서는 Freefall 비행 곡선(위로 휘는 2차 곡선, 거리에 따라 0.55~1.2초)을 따라 움직인다
- 사용자가 마우스를 움직이면 바로 멈춘다(사용자가 이김) → UserTookOver
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time

import render

u32 = ctypes.windll.user32
SPEED = float(__import__("os").environ.get("QDIVE_SPEED", "3.0"))  # 1.6 = Freefall '빠르게'. 실시간 지시라 더 빠르게(3.0)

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
MARK = 0x51D1  # 우리가 보낸 입력 표시 (dwExtraInfo)


class UserTookOver(Exception):
    pass


# 진짜 손이 움직였는지는 커서 위치가 아니라 하드웨어 입력으로 판단 (2026-12-21: 3D 앱이 커서를 옮기거나
# 우리 이동과 측정 사이 지연으로 '사용자가 움직임'이 잘못 걸려 판이 멈춤). WH_MOUSE_LL 훅에서
# LLMHF_INJECTED 가 없는 이동만 사람 것으로 센다. 훅을 못 걸면 예전처럼 위치 비교만.
_real = {"t": 0.0, "dist": 0.0, "pt": None, "ok": False}


def _start_hw_watch() -> None:
    import threading

    class MSLL(ctypes.Structure):
        _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)

    def run():
        def hook(n, wp, lp):
            if n == 0 and wp == 0x0200:  # WM_MOUSEMOVE
                m = ctypes.cast(lp, ctypes.POINTER(MSLL)).contents
                if not (m.flags & 0x1):  # LLMHF_INJECTED 아님 = 진짜 마우스
                    p = (m.pt.x, m.pt.y)
                    q = _real["pt"]
                    _real["dist"] += abs(p[0] - q[0]) + abs(p[1] - q[1]) if q else 0
                    _real["pt"], _real["t"] = p, time.time()
            return u32.CallNextHookEx(None, n, wt.WPARAM(wp), wt.LPARAM(lp))

        cb = PROC(hook)
        u32.SetWindowsHookExW.restype = wt.HHOOK
        u32.SetWindowsHookExW.argtypes = [ctypes.c_int, PROC, wt.HINSTANCE, wt.DWORD]
        u32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
        h = u32.SetWindowsHookExW(14, cb, None, 0)  # WH_MOUSE_LL
        if not h:
            return
        _real["ok"] = True
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass

    threading.Thread(target=run, daemon=True).start()
    t_end = time.time() + 1.0
    while not _real["ok"] and time.time() < t_end:
        time.sleep(0.02)


_start_hw_watch()


def real_move_since(t0: float) -> float:
    """t0 이후 진짜(주입 아닌) 마우스 이동 거리(px). 훅이 없으면 -1."""
    if not _real["ok"]:
        return -1.0
    return _real["dist"] if _real["t"] > t0 else 0.0


def _send(*inputs: INPUT):
    arr = (INPUT * len(inputs))(*inputs)
    u32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, data=0) -> INPUT:
    return INPUT(INPUT_MOUSE, _U(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, MARK)))


def _key(vk=0, scan=0, flags=0) -> INPUT:
    return INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(vk, scan, flags, 0, MARK)))


def cursor() -> tuple[int, int]:
    p = wt.POINT()
    u32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def front(hwnd: int) -> None:
    """창을 맨 앞으로. 최소화돼 있으면 되살림."""
    if u32.GetForegroundWindow() == hwnd:
        return
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
    _send(_key(0x12), _key(0x12, flags=KEYEVENTF_KEYUP))  # Alt 한 번: 앞으로 가져오기 제한 풀기
    u32.SetForegroundWindow(hwnd)
    time.sleep(0.06)


def glide(x: int, y: int, S: float = 1.5, on_plan=None) -> None:
    """Freefall 곡선을 따라 진짜 커서를 옮긴다. on_plan(flight) 로 동반자가 같은 곡선을 날게 한다."""
    sx, sy = cursor()
    f = render.Flight((sx, sy), (x, y), time.time(), S)
    f.dur /= SPEED
    if on_plan:
        on_plan(f)
    last = (sx, sy)
    t_start = time.time()
    _real["dist"] = 0.0
    while True:
        now = time.time()
        cur = cursor()
        if abs(cur[0] - last[0]) > 24 or abs(cur[1] - last[1]) > 24:
            moved = real_move_since(t_start)
            if moved < 0 or moved > 24:  # 진짜 손이 움직였을 때만 (훅이 없으면 예전 방식)
                print(f"  [진짜 마우스 이동 {moved:.0f}px, 커서 {cur} ≠ 예상 {last}]")
                raise UserTookOver()
            print(f"  [커서가 저절로 옮겨짐 {cur} ≠ {last}, 진짜 마우스 아님 - 계속]")
        u = f.progress(now)
        px, py = f.point(f.ease(u))
        last = (int(px), int(py))
        u32.SetCursorPos(*last)
        if u >= 1:
            break
        time.sleep(0.008)
    u32.SetCursorPos(x, y)


def click(x: int, y: int, double: bool = False, S: float = 1.5, on_plan=None) -> None:
    glide(x, y, S, on_plan)
    for _ in range(2 if double else 1):
        _send(_mouse(MOUSEEVENTF_LEFTDOWN), _mouse(MOUSEEVENTF_LEFTUP))
        time.sleep(0.05)


def drag(x1: int, y1: int, x2: int, y2: int, S: float = 1.5, on_plan=None, hold: float = 0.08) -> None:
    """누른 채 끌기 (게임 카드 사기·팔기·놓기, 그림 그리기). 시작점으로 날아가 누르고, 끝점까지 곧게 옮긴 뒤 놓는다.
    게임은 중간 움직임을 봐야 끌기로 알아서, 0.35초 동안 잘게 나눠 옮긴다."""
    glide(x1, y1, S, on_plan)
    _send(_mouse(MOUSEEVENTF_LEFTDOWN))
    time.sleep(hold)
    steps = 30
    try:
        for i in range(1, steps + 1):
            u = i / steps
            e = u * u * (3 - 2 * u)  # 부드럽게 출발·도착
            u32.SetCursorPos(int(x1 + (x2 - x1) * e), int(y1 + (y2 - y1) * e))
            time.sleep(0.35 / steps)
        time.sleep(hold)
    finally:
        _send(_mouse(MOUSEEVENTF_LEFTUP))


def _hwp_front() -> bool:
    """지금 앞 창이 한컴 한글인가 (창 클래스가 HwndWrapper[Hwp.exe;...] 이거나 초점 칸이 Hwp...)."""
    b = ctypes.create_unicode_buffer(128)
    u32.GetClassNameW(wt.HWND(u32.GetForegroundWindow()), b, 128)
    return "hwp" in b.value.lower()


def _hwp_breaks(text: str) -> bool:
    """한글(2022)은 유니코드 키의 아래 바이트가 0x30~0x39 이면 숫자로 받는다: 참(CC38)→8, 길(AE38)→8, 배(BC30)→0."""
    return any(ord(c) > 0xFF and 0x30 <= (ord(c) & 0xFF) <= 0x39 for c in text)


class _Clip:
    """클립보드를 통째로 보관했다가 되돌린다 (글·그림·파일 목록 모두. 메모리 덩어리가 아닌 형식은 윈도우가 다시 만들어 줌)."""
    SKIP = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}  # 비트맵 핸들·메타파일·팔레트 등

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
        raise OSError("클립보드를 열 수 없음")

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
    hide = c.u.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")  # 클립보드 기록(Win+V)에 안 남게
    try:
        c.put([(13, (text.replace("\r", "").replace("\n", "\r\n") + "\0").encode("utf-16-le")), (hide, b"\0")])
        key("ctrl+v")
        time.sleep(0.35)  # 앱이 읽어 갈 때까지
    finally:
        c.put(old)


def type_text(text: str) -> None:
    if _hwp_breaks(text) and _hwp_front():
        return _paste_text(text)
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            _send(_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP))
            continue
        code = ord(ch)
        _send(_key(0, code, KEYEVENTF_UNICODE), _key(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleep(0.004)


VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "backspace": 0x08, "escape": 0x1B, "esc": 0x1B,
      "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21,
      "pagedown": 0x22, "delete": 0x2E, "space": 0x20, "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
      "win": 0x5B, "f5": 0x74, "f2": 0x71}


def key(combo: str) -> bool:
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    vks = []
    for p in parts:
        if p in VK:
            vks.append(VK[p])
        elif len(p) == 1 and p.isascii() and p.isalnum():
            vks.append(ord(p.upper()))
        elif len(p) == 1:  # ] ; / 같은 기호는 글자 번호와 키 번호가 다름 (']' 의 0x5D 는 메뉴 키)
            sc = u32.VkKeyScanW(ctypes.c_wchar(p)) & 0xFFFF
            if sc == 0xFFFF:
                return False
            if sc & 0x100 and 0x10 not in vks:
                vks.append(0x10)
            vks.append(sc & 0xFF)
        else:
            return False
    # 방향키·Home·End·Delete 는 '확장 키' 표시가 없으면 숫자판 키로 취급돼 Shift 가 풀린다 (shift+end 로 선택이 안 됨)
    ext = lambda v: 0x0001 if (0x21 <= v <= 0x28 or v in (0x2D, 0x2E, 0x5B)) else 0  # noqa: E731
    _send(*[_key(v, flags=ext(v)) for v in vks])
    _send(*[_key(v, flags=ext(v) | KEYEVENTF_KEYUP) for v in reversed(vks)])
    return True


def scroll(hwnd: int, where: str, S: float = 1.5, on_plan=None) -> None:
    r = wt.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(r))
    cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    cur = cursor()
    if not (r.left < cur[0] < r.right and r.top < cur[1] < r.bottom):
        glide(cx, cy, S, on_plan)
    notches = {"up": 3, "down": -3, "top": 60, "bottom": -60}.get(where, -3)
    for _ in range(abs(notches)):
        _send(_mouse(MOUSEEVENTF_WHEEL, 120 if notches > 0 else -120))
        time.sleep(0.01)
