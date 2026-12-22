"""Q다이브 동반자 화면 (Freefall 맥 앱의 companion 을 윈도우로). 그림은 render.py, 여기서는 화면에 올리고 움직인다.

창 4개, 모두 맨 위·작업 표시줄 안 뜸·포커스 안 뺏음:
  sprite  동반자 + 날아갈 때 자국 + 누름 물결  (픽셀마다 투명도, 클릭 통과)
  bubble  말풍선 (Q다이브 말: 한 글자씩 / 내 말: 깜빡이는 커서)   (클릭 통과)
  pill    상태 알약(점·글·멈춤 단추) 또는 확인 알약(남은 시간·취소·지금)  (이것만 클릭을 받음)
  ink     화면 강조 표시(동그라미·화살표·사각형)  (클릭 통과)
움직임은 Freefall 값 그대로: 쉬는 중엔 마우스 (24,20) 옆을 용수철로 따라다님(k=120, 감쇠 0.72),
2초 뒤부터 3.6초 주기로 숨쉬기, 날 때는 위로 휘는 곡선·기울기·자국 12개, 오류는 0.4초 3번 흔들림,
끝은 초록 퍼짐 뒤 1.6초 있다 쉬는 중으로. 확인 알약은 시간이 다 되면 '취소'(Freefall 과 같음).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import queue
import threading
import time
from functools import lru_cache

import render

u32 = ctypes.windll.user32
gdi = ctypes.windll.gdi32
for fn, res in (("GetDC", ctypes.c_void_p), ("CreateCompatibleDC", ctypes.c_void_p),
                ("CreateDIBSection", ctypes.c_void_p), ("SelectObject", ctypes.c_void_p)):
    getattr(u32 if fn == "GetDC" else gdi, fn).restype = res
u32.GetDC.argtypes = [ctypes.c_void_p]
u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi.DeleteObject.argtypes = [ctypes.c_void_p]
gdi.DeleteDC.argtypes = [ctypes.c_void_p]
gdi.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                 ctypes.c_void_p, wt.DWORD]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


u32.UpdateLayeredWindow.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE),
                                    ctypes.c_void_p, ctypes.POINTER(wt.POINT), wt.DWORD,
                                    ctypes.POINTER(BLENDFUNCTION), wt.DWORD]

WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80000, 0x20, 0x80, 0x08000000, 0x8
S = float(__import__("os").environ.get("QDIVE_SCALE", "1.5"))  # pt → 화소
_SetWindowPos = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wt.UINT)(("SetWindowPos", ctypes.windll.user32))
HWND_TOPMOST = wt.HWND(-1)
HOME_FILE =__import__("os").path.join(__import__("os").path.dirname(__file__), "qdive_home.json")  # 끌어 옮긴 쉬는 자리


def dark_mode() -> bool:
    try:
        import winreg

        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:  # noqa: BLE001
        return False


class Layered:
    """픽셀마다 투명도가 있는 창 하나. show(그림, x, y) 로 내용·위치를 한 번에 바꾼다."""

    def __init__(self, tk, root, clickable=False):
        self.top = tk.Toplevel(root)
        self.top.overrideredirect(True)
        self.top.geometry("1x1+-100+-100")
        self.top.update_idletasks()
        self.hwnd = u32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
        ex = u32.GetWindowLongW(self.hwnd, -20) | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
        if not clickable:
            ex |= WS_EX_TRANSPARENT
        u32.SetWindowLongW(self.hwnd, -20, ex)
        try:  # 사용자 눈에는 보이되 화면 캡처(Q다이브가 모델에 보내는 화면)에는 안 찍히게 (Windows 10 2004+)
            if not (os.environ.get("QDIVE_SHOW_IN_CAPTURE") or os.environ.get("DEEPDIVE_SHOW_IN_CAPTURE")):  # 녹화용: 1 이면 영상에 동반자가 찍힘
                u32.SetWindowDisplayAffinity(self.hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
        except Exception:  # noqa: BLE001
            pass
        self.top.attributes("-topmost", True)
        self.visible = False
        self.pos = (0, 0)
        self.size = (0, 0)

    def show(self, img, x: int, y: int, alpha: float = 1.0):
        w, h = img.size
        data = render.premultiplied_bgra(img)
        screen = u32.GetDC(None)
        mem = gdi.CreateCompatibleDC(screen)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hbmp = gdi.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        old = gdi.SelectObject(mem, hbmp)
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(255 * alpha))), 1)
        u32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wt.POINT(int(x), int(y))), ctypes.byref(wt.SIZE(w, h)),
                                mem, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(blend), 2)
        gdi.SelectObject(mem, old)
        gdi.DeleteObject(hbmp)
        gdi.DeleteDC(mem)
        u32.ReleaseDC(None, screen)
        if not self.visible:
            u32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            self.visible = True
        # 맨 위 유지. 다른 모듈이 u32.SetWindowPos 선언을 바꿔 두면 조용히 실패해서(측정) 따로 선언한 것을 씀
        _SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        self.pos, self.size = (int(x), int(y)), (w, h)

    def hide(self):
        if self.visible:
            u32.ShowWindow(self.hwnd, 0)
            self.visible = False


@lru_cache(maxsize=900)
def buddy_cached(state, dark, mic_q, breath_q, phase_q, scale_q, tilt_q, burst_q, squish_q=0, angle_q=0):
    return render.buddy(state, S=S, dark=dark, now=phase_q / 16 * 1.1, mic=mic_q / 8, breath=breath_q / 12,
                        burst=None if burst_q < 0 else burst_q / 10 * 0.6, scale=1 + scale_q / 100, tilt=float(tilt_q),
                        squish=1 + squish_q / 100, squish_angle=float(angle_q))


def jelly(age: float) -> float:
    """착지·누름 뒤 젤리 출렁임: 세로로 찌그러졌다가 늘었다가 잦아듦 (squish, 90도 기준)."""
    if age < 0 or age > 0.6:
        return 1.0
    return 1 - 0.22 * math.exp(-age / 0.13) * math.cos(2 * math.pi * age / 0.2)


class Overlay:
    def __init__(self, on_stop=None):
        self.q: queue.Queue = queue.Queue()
        self.on_stop = on_stop  # 알약의 멈춤 단추
        self.ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(5)

    # ---- 다른 스레드에서 부르는 것 ----
    def state(self, name: str, text: str = ""):
        """idle / listening / thinking / working / waiting / paused / error / done"""
        self.q.put(("state", name, text))

    def level(self, v: float):
        self.q.put(("level", max(0.0, min(1.0, v))))

    def fly(self, flight):
        """drive.py 가 진짜 커서를 옮길 곡선을 동반자도 같이 난다."""
        self.q.put(("fly", flight, True))

    def move_click(self, x: int, y: int, double: bool = False):
        """백그라운드 모드: 동반자만 날아가 누름 표시. 다 날 때까지 기다린다."""
        box: list = []
        ev = threading.Event()
        self.q.put(("fly_to", x, y, double, box, ev))
        ev.wait(0.3)
        if box:
            time.sleep(max(0.0, box[0].t0 + box[0].dur - time.time()))

    def bot(self, text: str):
        self.q.put(("bubble", text, "say"))

    def user(self, text: str):
        self.q.put(("bubble", text, "transcript"))

    def status(self, text: str):
        self.q.put(("label", text))

    def mark(self, kind: str, x: int, y: int, w: int = 0, h: int = 0, x2: int = 0, y2: int = 0):
        self.q.put(("mark", kind, x, y, w, h, x2, y2))

    def clear(self):
        self.q.put(("clear",))

    def confirm(self, text: str, seconds: int = 10) -> str:
        """확인 알약. 'go'(지금) / 'cancel'(취소 또는 시간 다 됨: Freefall 과 같음)."""
        box: list = []
        ev = threading.Event()
        self.q.put(("confirm", text, float(seconds), box, ev))
        ev.wait(seconds + 5)
        return box[0] if box else "cancel"

    # ---- tkinter 스레드 ----
    def _run(self):
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        dark = dark_mode()
        sprite = Layered(tk, root, clickable=True)  # 끌어서 옮길 수 있게 (클릭이 뒤 앱으로 새지 않음)
        bubble_w = Layered(tk, root)
        pill_w = Layered(tk, root, clickable=True)
        # 강조 표시: 화면 전체 투명 캔버스 (색 하나를 뚫는 방식)
        ink = tk.Toplevel(root)
        ink.overrideredirect(True)
        ink.attributes("-topmost", True)
        KEY = "#010203"
        ink.attributes("-transparentcolor", KEY)
        x0, y0 = u32.GetSystemMetrics(76), u32.GetSystemMetrics(77)
        VW, VH = u32.GetSystemMetrics(78), u32.GetSystemMetrics(79)
        ink.geometry(f"{VW}x{VH}+{x0}+{y0}")
        canvas = tk.Canvas(ink, width=VW, height=VH, bg=KEY, highlightthickness=0)
        canvas.pack()
        ink.update_idletasks()
        ih = u32.GetParent(ink.winfo_id()) or ink.winfo_id()
        u32.SetWindowLongW(ih, -20, u32.GetWindowLongW(ih, -20) | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        try:
            if not (os.environ.get("QDIVE_SHOW_IN_CAPTURE") or os.environ.get("DEEPDIVE_SHOW_IN_CAPTURE")):
                u32.SetWindowDisplayAffinity(ih, 0x11)  # 강조 표시도 캡처에서 빼기
        except Exception:  # noqa: BLE001
            pass

        # 쉬는 자리(home): 마우스를 따라다니지 않고 주 모니터 위 가운데에 떠 있음. 끌어서 옮기면 기억함.
        home = [u32.GetSystemMetrics(0) / 2, 70 * S]
        try:
            with open(HOME_FILE, encoding="utf-8") as fh:
                saved = json.load(fh)
            if x0 <= saved[0] < x0 + VW and y0 <= saved[1] < y0 + VH:
                home = [float(saved[0]), float(saved[1])]
        except Exception:  # noqa: BLE001
            pass
        m = {"state": "idle", "label": "", "changed": time.time(), "tip": list(home), "vel": [0.0, 0.0], "home": home,
             "drag": None, "drag_btn": False,
             "mic": 0.0, "flight": None, "ripple": None, "burst": None, "error_t": None, "reset": None,
             "bubble": None, "confirm": None, "marks": [], "hold_until": 0.0, "last": time.time(),
             "pill_rects": {}, "pill_hover": False, "prev_tip": None, "speed": (0.0, 0.0), "jelly_t": None}

        def set_state(s, text=""):
            if s == m["state"] and text == m["label"]:
                return
            m["state"], m["label"], m["changed"] = s, text, time.time()
            m["reset"] = None
            if s in ("done", "listening"):
                m["jelly_t"] = time.time()
            if s == "done":
                m["burst"] = time.time()
                m["reset"] = time.time() + 1.6
            if s == "error":
                m["error_t"] = time.time()
                m["reset"] = time.time() + 4.0

        def on_pill_click(x, y):
            for name, (a, b, c, d) in m["pill_rects"].items():
                if a - 3 <= x <= c + 3 and b - 3 <= y <= d + 3:
                    if name == "stop" and self.on_stop:
                        threading.Thread(target=self.on_stop, daemon=True).start()
                    elif name in ("cancel", "now") and m["confirm"]:
                        _, _, _, box, done_ev = m["confirm"]
                        box.append("go" if name == "now" else "cancel")
                        done_ev.set()
                        m["confirm"] = None
                        set_state("working")

        btn = {"down": False}

        def poll_click():
            """알약 위 클릭: 반투명 창은 Tk 이벤트가 어긋날 수 있어 버튼 상태를 직접 읽는다."""
            down = bool(u32.GetAsyncKeyState(0x01) & 0x8000)
            if down and not btn["down"] and pill_w.visible:
                c = wt.POINT()
                u32.GetCursorPos(ctypes.byref(c))
                px, py = pill_w.pos
                w, h = pill_w.size
                if px <= c.x < px + w and py <= c.y < py + h:
                    on_pill_click(c.x - px, c.y - py)
            btn["down"] = down

        def frame():
            now = time.time()
            dt = min(0.05, now - m["last"])
            m["last"] = now
            # 큐
            try:
                while True:
                    msg = self.q.get_nowait()
                    k = msg[0]
                    if k == "state":
                        set_state(msg[1], msg[2])
                    elif k == "label":
                        m["label"] = msg[1]
                    elif k == "level":
                        m["mic"] = m["mic"] * 0.4 + msg[1] * 0.6
                    elif k == "fly":
                        m["flight"] = msg[1]
                        set_state("working", m["label"] if m["state"] == "working" else "")
                    elif k == "fly_to":
                        f = render.Flight(tuple(m["tip"]), (msg[1], msg[2]), now, S)
                        f.dur /= 1.6
                        m["flight"] = f
                        m["double"] = msg[3]
                        msg[4].append(f)
                        msg[5].set()
                        set_state("working")
                    elif k == "bubble":
                        m["bubble"] = (msg[1], msg[2], now)
                    elif k == "mark":
                        m["marks"].append((now,) + tuple(msg[1:]))
                        draw_marks()
                    elif k == "clear":
                        m["marks"].clear()
                        draw_marks()
                    elif k == "confirm":
                        m["confirm"] = (msg[1], msg[2], now, msg[3], msg[4])
                        set_state("waiting")
            except queue.Empty:
                pass
            # 동반자 위치
            st = m["state"]
            tilt, scale, trail = 0.0, 1.0, []
            f = m["flight"]
            if f is not None:
                pt, tilt, scale = f.pose(now)
                m["tip"] = [pt[0], pt[1]]
                trail = f.trail(now)
                if f.finished(now):
                    m["flight"] = None
                    m["ripple"] = (f.t[0], f.t[1], now)
                    m["jelly_t"] = now  # 착지하며 말랑
                    m["hold_until"] = now + 1.2
                    m["vel"] = [0.0, 0.0]
            # 끌어 옮기기: 동반자 위에서 왼쪽 버튼을 누르고 끌면 쉬는 자리가 따라옴
            down = bool(u32.GetAsyncKeyState(0x01) & 0x8000)
            c = wt.POINT()
            u32.GetCursorPos(ctypes.byref(c))
            if down and not m["drag_btn"] and sprite.visible and f is None:
                sx_, sy_ = sprite.pos
                sw_, sh_ = sprite.size
                if sx_ <= c.x < sx_ + sw_ and sy_ <= c.y < sy_ + sh_:
                    m["drag"] = (m["home"][0] - c.x, m["home"][1] - c.y)
            if m["drag"] is not None:
                if down:
                    m["home"][0], m["home"][1] = c.x + m["drag"][0], c.y + m["drag"][1]
                    m["tip"] = list(m["home"])
                    m["vel"] = [0.0, 0.0]
                else:
                    m["drag"] = None
                    try:
                        with open(HOME_FILE, "w", encoding="utf-8") as fh:
                            json.dump([int(m["home"][0]), int(m["home"][1])], fh)
                    except Exception:  # noqa: BLE001
                        pass
            m["drag_btn"] = down
            if f is None and m["drag"] is None and st not in ("working", "waiting") and now > m["hold_until"]:
                tx, ty = m["home"]  # 일이 끝나면 쉬는 자리로 돌아감 (마우스를 따라가지 않음)
                kk, damp = 120.0, 2 * math.sqrt(120.0) * 0.72
                for i in (0, 1):
                    target = (tx, ty)[i]
                    a = kk * (target - m["tip"][i]) - damp * m["vel"][i]
                    m["vel"][i] += a * dt
                    m["tip"][i] += m["vel"][i] * dt
            # 숨쉬기·흔들림·끝 퍼짐
            breath = 0.0
            if f is None and now - m["changed"] > 2:
                breath = (1 - math.cos(2 * math.pi * (now - m["changed"] - 2) / render.BREATH_PERIOD)) / 2
            shake = 0.0
            if m["error_t"] and now - m["error_t"] < 0.4:
                e = now - m["error_t"]
                shake = 6 * S * math.sin(e / 0.4 * 3 * 2 * math.pi) * (1 - e / 0.4)
            burst = (now - m["burst"]) if m["burst"] and now - m["burst"] < 0.7 else None
            if m["reset"] and now > m["reset"]:
                set_state("idle")
            # 말랑함: 빠르기만큼 움직이는 쪽으로 늘어나고, 착지 뒤엔 젤리처럼 출렁
            pv = m["prev_tip"]
            if pv is not None and dt > 0:
                vx, vy = (m["tip"][0] - pv[0]) / dt, (m["tip"][1] - pv[1]) / dt
                sx_, sy_ = m["speed"]
                m["speed"] = (sx_ * 0.6 + vx * 0.4, sy_ * 0.6 + vy * 0.4)
            m["prev_tip"] = tuple(m["tip"])
            spd = math.hypot(*m["speed"])
            squish, sq_ang = 1 + min(0.28, spd / (S * 2400)), math.degrees(math.atan2(m["speed"][1], m["speed"][0]))
            if m["jelly_t"] is not None:
                j = jelly(now - m["jelly_t"])
                if j != 1.0:
                    squish, sq_ang = j, 90.0
                elif now - m["jelly_t"] > 0.6:
                    m["jelly_t"] = None
            if squish < 1.02 and squish > 0.98:
                squish = 1.0
            # 동반자 그림 (같은 모양은 다시 쓰기)
            img, tip = buddy_cached(st, dark, int(round(m["mic"] * 8)) if st == "listening" else 0,
                                    int(round(breath * 12)), int(((now % 1.1) / 1.1) * 16) if st == "thinking" else 0,
                                    int(round((scale - 1) * 100 / 2)) * 2, int(round(tilt / 4)) * 4,
                                    int(burst / 0.6 * 10) if burst is not None and burst < 0.6 else -1,
                                    int(round((squish - 1) * 25)) * 4, int(round(sq_ang / 15)) * 15 if squish != 1.0 else 0)
            bx, by = m["tip"][0] - tip[0] + shake, m["tip"][1] - tip[1]
            rip = m["ripple"]
            if rip and now - rip[2] > 0.6:
                m["ripple"] = rip = None
            if trail or rip:
                pts = [(bx, by), (bx + img.size[0], by + img.size[1])]
                pts += [(t[0][0], t[0][1]) for t in trail]
                if rip:
                    pts += [(rip[0] - 30 * S, rip[1] - 30 * S), (rip[0] + 30 * S, rip[1] + 30 * S)]
                ox, oy = int(min(p_[0] for p_ in pts)) - 8, int(min(p_[1] for p_ in pts)) - 8
                W = int(max(p_[0] for p_ in pts)) + 8 - ox
                H = int(max(p_[1] for p_ in pts)) + 8 - oy
                big = render.trail_and_ripple((W, H), (ox, oy), trail, (rip[0], rip[1], now - rip[2]) if rip else None,
                                              S=S, dark=dark)
                big.alpha_composite(img, (int(bx - ox), int(by - oy)))
                sprite.show(big, ox, oy)
            else:
                sprite.show(img, bx, by)
            center = (m["tip"][0] + 13 * S, m["tip"][1] + 13 * S)
            # 말풍선 (몸 중심에서 16pt 옆, 화면 오른쪽 끝이면 왼쪽으로)
            b = m["bubble"]
            if b:
                text, style, t0 = b
                if style == "say" and render.bubble_opacity(text, now - t0) <= 0:
                    m["bubble"] = None
                    bubble_w.hide()
                elif style == "transcript" and now - t0 > 8:
                    m["bubble"] = None
                    bubble_w.hide()
                else:
                    flip = center[0] + 24 * S + 240 * S > x0 + VW
                    bimg, op = render.speech_bubble(text, style, now - t0, tail_left=not flip, S=S, dark=dark)
                    pad = 14
                    if flip:
                        x = center[0] - 16 * S - bimg.size[0] + pad
                    else:
                        x = center[0] + 16 * S - pad
                    bubble_w.show(bimg, x, center[1] - bimg.size[1] / 2 - 4 * S * (1 - op), op)
            else:
                bubble_w.hide()
            # 알약 (몸 중심 아래 22pt)
            cf = m["confirm"]
            if cf:
                text, total, t0, box, ev = cf
                remaining = total - (now - t0)
                if remaining <= 0:
                    box.append("cancel")
                    ev.set()
                    m["confirm"] = None
                    set_state("idle")
                else:
                    pimg, rects = render.confirm_pill(text, remaining, total, S=S, dark=dark)
                    m["pill_rects"] = rects
                    pill_w.show(pimg, center[0] - pimg.size[0] / 2, center[1] + (render.PILL_GAP + 15) * S - pimg.size[1] / 2)
            elif st != "idle":
                word = m["label"] or render.STATE_WORD_KO.get(st, "")
                if word:
                    pimg, rects = render.label_pill(st, word, S=S, dark=dark, now=now)
                    m["pill_rects"] = rects
                    pill_w.show(pimg, center[0] - pimg.size[0] / 2, center[1] + (render.PILL_GAP + 15) * S - pimg.size[1] / 2)
                else:
                    pill_w.hide()
            else:
                pill_w.hide()
            poll_click()
            # 강조 표시 수명
            if m["marks"] and any(now - mk[0] > 8 for mk in m["marks"]):
                m["marks"] = [mk for mk in m["marks"] if now - mk[0] <= 8]
                draw_marks()
            root.after(16, frame)

        def draw_marks():
            canvas.delete("all")
            col = "#FF6233"
            for _, kind, x, y, w, h, x2, y2 in m["marks"]:
                ax, ay = x - x0, y - y0
                if kind == "circle":
                    r = w or 40
                    canvas.create_oval(ax - r, ay - r, ax + r, ay + r, outline=col, width=4)
                elif kind == "box":
                    canvas.create_rectangle(ax, ay, ax + w, ay + h, outline=col, width=4)
                elif kind == "arrow":
                    canvas.create_line(ax, ay, x2 - x0, y2 - y0, fill=col, width=5, arrow="last", arrowshape=(18, 22, 8))

        # 자주 쓰는 모양은 미리 그려 둠 (첫 동작이 끊기지 않게)
        def warm():
            for st in ("idle", "listening", "thinking", "working", "done", "paused", "error", "waiting"):
                for br in range(0, 13, 2):
                    buddy_cached(st, dark, 0, br, 0, 0, 0, -1)
            for ph in range(16):
                buddy_cached("thinking", dark, 0, 0, ph, 0, 0, -1)

        threading.Thread(target=warm, daemon=True).start()
        self.ready.set()
        frame()
        root.mainloop()
