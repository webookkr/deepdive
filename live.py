"""딥다이브 라이브 모드 (집 PC 쪽). 워크스테이션 중계기(server/relay.py)와 웹소켓 하나로 붙는다.

- 화면: 대상 앱 창을 0.25초마다 찍어 바뀌었을 때만 보낸다(최대 초당 4장, 안 바뀌면 2초에 1장).
  가려져 있어도 찍힌다(PrintWindow). 1280px JPEG q80 (위치 모델이 이 크기에서 가장 정확: 측정).
- 말: 말이 끝나면(ptt.py 의 소리 감지) 받아쓰기 없이 소리를 그대로 보낸다. 중계기에서 모델이 직접 듣는다.
- 동작: 중계기가 보내는 'click X Y / type / key / scroll / say' 를 omni.execute 로 그 창에 바로 실행하고
  끝났다고 알린다. 중계기는 그 뒤 이미 흘러 들어온 새 화면을 보고 다음을 정한다.

  python ptt.py --live                       # 기본 주소(아래 RELAY_URL)
  python ptt.py --live wss://.../live        # 주소 지정
"""

from __future__ import annotations

import base64
import io
import json
import threading
import os
import re
import time
import uuid

import numpy as np
from PIL import Image

import look
import omni
import tools
from trace_rec import REC  # 학습용 기록 (화면·지시·동작·결과)

# 테일넷 안: wss://<home-server>.<tailnet>:8447/live
# 밖(일반 PC): 환경 변수 QDIVE_RELAY=wss://<home-server>.<tailnet>/qdive/live  QDIVE_KEY=<열쇠>
_env = __import__("os").environ
RELAY_URL = _env.get("DEEPDIVE_RELAY") or _env.get("QDIVE_RELAY") or "wss://<home-server>.<tailnet>:8447/live"
EDGE = 1280
TICK_S = 0.25  # 화면 확인 간격
IDLE_S = 2.0  # 안 바뀌어도 이만큼마다 한 장 (모델이 늘 최근 화면을 갖게)
CHANGE_MIN = 0.002  # 작은 그림에서 바뀐 칸 비율이 이보다 크면 '바뀜' (커서 깜빡임은 무시)
# 보는 범위: screen = 마우스가 있는 모니터 전체(작업표시줄·다른 앱 포함, Skydive처럼) / window = 대상 앱 창 하나
# (창 하나만 보면 작업표시줄의 배틀넷 같은 것을 못 보고 그 창 안의 엉뚱한 것을 누름: 실제 사용)
VIEW = __import__("os").environ.get("QDIVE_VIEW", "screen")


def _monitor_at_cursor(hwnd: int | None = None) -> tuple[int, int, int, int]:
    """대상 창이 있는 모니터(없거나 최소화면 마우스가 있는 모니터)의 (left, top, right, bottom).
    실사용 2026-12-18: 하스스톤은 왼쪽, 마우스는 오른쪽 모니터에 있어 모델이 게임을 못 보고 작업표시줄만 눌렀음."""
    import ctypes
    import ctypes.wintypes as wt

    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    u = ctypes.windll.user32
    gi = ctypes.WINFUNCTYPE(wt.BOOL, ctypes.c_void_p, ctypes.POINTER(MI))(("GetMonitorInfoW", u))
    if hwnd and u.IsWindowVisible(hwnd) and not u.IsIconic(hwnd):
        mon = ctypes.WINFUNCTYPE(ctypes.c_void_p, wt.HWND, wt.DWORD)(("MonitorFromWindow", u))(hwnd, 2)
    else:
        p = wt.POINT()
        u.GetCursorPos(ctypes.byref(p))
        mon = ctypes.WINFUNCTYPE(ctypes.c_void_p, wt.POINT, wt.DWORD)(("MonitorFromPoint", u))(p, 2)
    mi = MI()
    mi.cbSize = ctypes.sizeof(MI)
    gi(mon, ctypes.byref(mi))
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def _grab_screen(hwnd: int | None = None) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """대상 앱이 있는 모니터를 찍고, 마우스가 그 화면 안이면 그 자리에 빨간 화살표와 고리를 그려 넣는다
    ('지금 마우스 있는 곳' 같은 말을 모델이 알아보게. 화면 찍기에는 원래 커서가 안 찍힘)."""
    import ctypes
    import ctypes.wintypes as wt
    from PIL import ImageDraw, ImageGrab

    rect = _monitor_at_cursor(hwnd)
    img = ImageGrab.grab(bbox=rect, all_screens=True).convert("RGB")
    p = wt.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    x, y = p.x - rect[0], p.y - rect[1]
    d = ImageDraw.Draw(img)
    d.ellipse((x - 22, y - 22, x + 22, y + 22), outline=(255, 0, 0), width=4)
    d.polygon([(x, y), (x, y + 26), (x + 7, y + 19), (x + 18, y + 19)], fill=(255, 0, 0), outline=(255, 255, 255))
    return img, rect


def _top_windows() -> dict[int, tuple[str, int]]:
    """보이는 최상위 창 {hwnd: (제목, pid)}."""
    import ctypes
    import ctypes.wintypes as wt

    u = ctypes.windll.user32
    out = {}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if u.IsWindowVisible(h) and not u.GetWindow(h, 4):  # GW_OWNER 없는 본창만
            t = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, t, 256)
            if t.value:
                p = wt.DWORD()
                u.GetWindowThreadProcessId(h, ctypes.byref(p))
                out[h] = (t.value, p.value)
        return True
    u.EnumWindows(cb, 0)
    return out


def _pid(hwnd: int) -> int:
    import ctypes
    import ctypes.wintypes as wt

    p = wt.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


def _own_window_at(x: int, y: int) -> int:
    """화면 (x, y) 의 최상위 창이 이 프로세스(채팅창·막대·동반자) 것이면 그 창 핸들, 아니면 0."""
    import ctypes
    import ctypes.wintypes as wt

    u = ctypes.windll.user32
    hw = ctypes.WINFUNCTYPE(wt.HWND, wt.POINT)(("WindowFromPoint", u))(wt.POINT(x, y))
    root = u.GetAncestor(hw, 2) if hw else 0
    return root if root and _pid(root) == os.getpid() else 0


def _plan_text(steps: list, width: int = 46) -> str:
    """체크리스트를 채팅창용 몇 줄로: 끝난 건 접고, 지금 단계와 다음 2개만 펼침."""
    mark = {"done": "✓", "checking": "?", "current": "▶", "pending": "·"}
    done = [x for x in steps if x.get("status") == "done"]
    rest = [x for x in steps if x.get("status") != "done"]
    rest.sort(key=lambda x: x.get("status") != "checking")  # 확인 중(?)을 맨 위에
    lines = [f"계획 {len(done)}/{len(steps)} 끝"]
    if done:
        last = done[-1]
        lines.append(f"✓ {last.get('n', '')}. {str(last.get('text', ''))[:width]}")
    for x in rest[:3]:
        t = f"{mark.get(x.get('status'), '·')} {x.get('n', '')}. {str(x.get('text', ''))[:width]}"
        if x.get("status") == "checking":
            t += " (확인 중)"
        if x.get("rollback"):
            t += f" (되돌림 {x['rollback']})"
        if x.get("status") == "current":
            if x.get("tries"):
                t += f" (재시도 {x['tries']})"
            if x.get("done_when"):
                t += f"\n   └ 끝 조건: {str(x['done_when'])[:width]}"
        lines.append(t)
    if len(rest) > 3:
        lines.append(f"· … {len(rest) - 3}단계 더")
    return "\n".join(lines)


def _is_floating_overlay(hwnd: int) -> bool:
    """동반자 아이콘·'하는 중' 알약처럼 떠 있는 투명 창 (채팅창이 아님)."""
    import ctypes

    ex = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
    return bool(ex & 0x80000) and bool(ex & 0x80)  # WS_EX_LAYERED + WS_EX_TOOLWINDOW


def _floating_overlays() -> list:
    """이 프로세스의 보이는 동반자·알약 창들."""
    import ctypes
    import ctypes.wintypes as wt

    u, out = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def each(h, _l):
        if u.IsWindowVisible(h) and _pid(h) == os.getpid() and _is_floating_overlay(h):
            out.append(h)
        return True

    u.EnumWindows(each, 0)
    return out


class _ClickThrough:
    """잠깐 창을 클릭 투과로: 동반자가 대상 앱의 칸 위에 떠 있어도 그 칸이 눌리게 (2026-12-21 실측:
    최대화한 SolidCraft 의 길이 칸 위에 동반자가 있어 클릭 7번이 거부됨)."""

    def __init__(self, hwnds):
        import ctypes

        self.u, self.hwnds, self.old = ctypes.windll.user32, list(hwnds), []

    def __enter__(self):
        for h in self.hwnds:
            ex = self.u.GetWindowLongW(h, -20)
            self.old.append(ex)
            self.u.SetWindowLongW(h, -20, ex | 0x20)  # WS_EX_TRANSPARENT
        return self

    def __exit__(self, *a):
        for h, ex in zip(self.hwnds, self.old):
            self.u.SetWindowLongW(h, -20, ex)


def _unescape_newlines(text: str) -> str:
    """모델이 한 줄로 보낸 여러 줄 입력('RECTANG\\nT\\n2700')의 글자 \\n 을 Enter 로 (2026-12-21).
    경로를 망치지 않게: 'D:\\new' 처럼 드라이브 콜론 바로 뒤, 또는 \\n 말고 다른 역슬래시가 있는 글(경로)은 그대로."""
    if "\\n" not in text:
        return text
    if "\\" in text.replace("\\n", "") or ":\\n" in text:
        return text
    return text.replace("\\n", "\n")


def _see_file(path: str) -> tuple[str, str | None]:
    """see <경로>: 그림 파일을 두뇌에게 바로 보여 줌 (사진 앱을 열고 닫느라 헤매지 않게, 2026-12-21).
    긴 변 1600px 이하 JPEG base64. 결과 글에는 원래 크기를 적는다.
    see <경로> x0 y0 x1 y1 (0~1000 눈금): 그 부분만 원래 해상도에서 잘라 키워 보여 줌 (큰 도면의 작은 글자·모서리, 2026-12-22)."""
    m = re.match(r'^(.*?)"?\s+(\d{1,4})[\s,]+(\d{1,4})[\s,]+(\d{1,4})[\s,]+(\d{1,4})$', path.strip())
    box = None
    if m and not os.path.isfile(path.strip().strip('"')):
        path, box = m.group(1), [min(1000, int(v)) for v in m.groups()[1:]]
        if box[2] - box[0] < 10 or box[3] - box[1] < 10:
            return "bad region: give x0 y0 x1 y1 on a 0-1000 grid of the image, x0 < x1 and y0 < y1", None
    p = path.strip().strip('"')
    if not os.path.isfile(p):
        return f"no such file: {p}", None
    try:
        img = Image.open(p)
        w, h = img.size
        img = img.convert("RGB")
        if box:
            img = img.crop((box[0] * w // 1000, box[1] * h // 1000, max(1, box[2] * w // 1000), max(1, box[3] * h // 1000)))
            k = min(4.0, 1600 / max(img.size))
            if k > 1:
                img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
        img.thumbnail((1600, 1600))
        b = io.BytesIO()
        img.save(b, "JPEG", quality=85)
        if box:
            return (f"close-up attached (region {box[0]} {box[1]} {box[2]} {box[3]} of {w}x{h} px, shown at {img.width}x{img.height})",
                    base64.b64encode(b.getvalue()).decode())
        return f"image attached ({w}x{h} px, shown at {img.width}x{img.height})", base64.b64encode(b.getvalue()).decode()
    except Exception as e:  # noqa: BLE001
        return f"cannot read image: {e}", None


def _small(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L").resize((160, 100)), dtype=np.int16)


class LiveClient:
    def __init__(self, url: str, window_for, speak=None, log=print, app_source=None, overlay=None, drive=True):
        """window_for(app) -> hwnd 또는 None. speak(text): 소리 내어 읽기.
        app_source() -> 지금 대상 앱 (말하기 전부터 그 앱 화면을 흘려 두려고)."""
        self.url, self.window_for, self.speak, self.log = url, window_for, speak, log
        self.app_source = app_source
        self.overlay = overlay  # overlay.Overlay: 동반자 (없으면 안 그림)
        self.drive = drive  # True: 진짜 마우스·키보드 (Freefall Drive) / False: 창에 신호만 (Background)
        self.chat = None  # chat.ChatWindow: 글로 지시 + 일시정지/계속/멈춤 (붙이면 씀)
        if overlay is not None:
            overlay.on_stop = self.stop  # 알약의 멈춤 단추
        self.app = ""
        self.ws = None
        self.connected = threading.Event()
        self.busy_until = 0.0
        self.pending: dict[str, float] = {}  # 보낸 지시 id -> 보낸 시각
        self.lock = threading.Lock()
        self._last_small: np.ndarray | None = None
        self._last_sent = 0.0
        self._kick = threading.Event()
        # 중계기가 '늘 듣는 모델'(MiniCPM-o)을 쓰면 hello 로 알려 줌: 그때는 말을 끊어 보내지 않고 소리를 계속 흘림
        self.stream = False
        self._last_heard = 0.0  # 중계기가 마지막으로 지시를 알아들은 시각
        self._abuf: list[np.ndarray] = []
        self._alock = threading.Lock()
        threading.Thread(target=self._connect_loop, daemon=True).start()
        threading.Thread(target=self._frames_loop, daemon=True).start()
        if os.environ.get("DEEPDIVE_STOP_FILE"):
            threading.Thread(target=self._stop_file_loop, args=(os.environ["DEEPDIVE_STOP_FILE"],), daemon=True).start()

    # ---- 연결 ----
    def _connect_loop(self):
        import websocket  # pip install websocket-client

        while True:
            try:
                key = _env.get("DEEPDIVE_KEY") or _env.get("QDIVE_KEY") or ""
                ws = websocket.create_connection(self.url, timeout=10, enable_multithread=True,
                                                 header=[f"x-qdive-key: {key}"] if key else None)
                ws.settimeout(None)
                self.ws = ws
                self._last_small = None  # 다시 붙으면 첫 화면부터 보냄
                self.connected.set()
                self.log("  [라이브 중계기 연결됨]")
                self._kick.set()
                while True:
                    raw = ws.recv()
                    if not raw:
                        break
                    self._on_message(json.loads(raw))
            except Exception as e:  # noqa: BLE001
                if self.connected.is_set():
                    self.log("  [라이브 연결 끊김]", e)
                else:
                    self.log("  [라이브 연결 실패 - 3초 뒤 다시]", e)
            self.connected.clear()
            self.ws = None
            self.stream = False  # 다시 붙으면 중계기가 hello 로 다시 알려 줌
            time.sleep(3)

    def _send(self, **msg) -> bool:
        ws = self.ws
        if ws is None:
            return False
        try:
            with self.lock:
                ws.send(json.dumps(msg, ensure_ascii=False))
            return True
        except Exception:  # noqa: BLE001
            return False

    def _end_handoff(self):
        if getattr(self, "handoff", False):
            self.handoff = False
            self.log("  ✋ 사람 차례 끝")
            if self.chat:
                self.chat.handoff("")

    def _handoff_done(self):
        """채팅창 '다 했어요' 단추: 중계기에 이어가라고 알림."""
        self._end_handoff()
        self._send(t="resume")
        self._kick.set()

    # ---- 화면 ----
    def _frames_loop(self):
        while True:
            self._kick.wait(TICK_S)
            force = self._kick.is_set()
            self._kick.clear()
            if self.app_source and not self.busy:
                a = self.app_source()
                if a and a != self.app:
                    self.watch(a)
                    force = True
            if not self.connected.is_set() or (VIEW != "screen" and not self.app):
                continue
            if getattr(self, "handoff", False):  # 사람이 비밀번호 등을 넣는 동안엔 화면을 안 찍고 안 보냄
                continue
            try:
                if VIEW == "screen":
                    now_ = time.time()
                    if self.app and now_ - getattr(self, "_hw_t", 0) > 2:  # 대상 창은 2초마다만 다시 찾음
                        self._hw, self._hw_t = self._target(), now_
                    img, rect = _grab_screen(getattr(self, "_hw", None) if self.app else None)
                else:
                    hwnd = self.window_for(self.app)
                    if not hwnd:
                        continue
                    img, rect = look.window_image(hwnd), None
            except Exception:  # noqa: BLE001
                continue
            if img.width < 50 or img.height < 50:  # 최소화된 창
                continue
            small = _small(img)
            now = time.time()
            if self._last_small is None or self._last_small.shape != small.shape:
                frac = 1.0
            else:
                frac = float(np.mean(np.abs(small - self._last_small) > 12))
            changed = frac > CHANGE_MIN
            if not (force or changed or now - self._last_sent >= IDLE_S):
                continue
            im = img.copy()
            im.thumbnail((EDGE, EDGE))
            b = io.BytesIO()
            im.convert("RGB").save(b, "JPEG", quality=80)
            if self._send(t="frame", app=self.app or "screen", w=img.width, h=img.height, change=round(frac, 4),
                          jpeg=base64.b64encode(b.getvalue()).decode()):
                self._last_small, self._last_sent = small, now
                if _env.get("DEEPDIVE_TIMING") and getattr(self, "_t_did", 0) and not getattr(self, "_t_frame", 0):
                    self._t_frame = now  # 동작 결과 뒤 첫 화면
                self._frame_rect = rect  # 모델이 본 화면 = 좌표의 기준
                REC.frame_sent(b.getvalue(), {"w": img.width, "h": img.height, "img_w": im.width,
                                              "img_h": im.height, "rect": rect})

    def watch(self, app: str):
        """이 앱 화면을 흘려보내기 시작 (바뀌면 바로 한 장)."""
        if app and app != self.app:
            self.app = app
            self.target_hwnd = 0  # 다른 앱으로 바뀜: open 으로 고정한 창은 놓음
            self._last_small = None
            self._kick.set()

    # ---- 말 ----
    def audio(self, f: np.ndarray):
        """마이크 소리 조각(16kHz int16)을 모았다가 0.5초마다 중계기로 (늘 듣기 모드)."""
        if not (self.stream and self.connected.is_set()):
            return
        with self._alock:
            self._abuf.append(f.astype(np.int16).ravel())
            n = sum(len(x) for x in self._abuf)
            if n < 8000:
                return
            pcm = np.concatenate(self._abuf)
            self._abuf = []
        self._send(t="audio", pcm=base64.b64encode(pcm.tobytes()).decode())

    def utter(self, wav: bytes, app: str) -> bool:
        if not self.connected.is_set():
            return False
        self.watch(app)
        # 늘 듣기 모드여도 말 조각은 바로 보낸다: 지시는 Whisper 받아쓰기가 기준.
        # (실사용 2026-12-18: MiniCPM-o 는 '플레이 눌러봐'를 '하스스톤/전쟁'으로 듣거나 중국어로 답하거나, 일하는 중엔 아예 침묵)
        rid = uuid.uuid4().hex[:8]
        self.pending[rid] = time.time()
        self.busy_until = time.time() + 30
        self._ov("state", "thinking")
        return self._send(t="utter", id=rid, app=self.app, wav=base64.b64encode(wav).decode())

    def utter_text(self, text: str, app: str = "") -> bool:
        """채팅창에서 쓴 지시 (마이크 없이). 일하는 중에 보내면 끼어들기처럼 새 지시가 된다."""
        if not self.connected.is_set():
            self._ov("state", "error", "중계기에 아직 연결 안 됨")
            if self.chat:
                self.chat.say("중계기에 아직 연결되지 않았어요. 잠시 뒤 다시 보내 주세요.")
            return False
        if app:
            self.watch(app)
        rid = uuid.uuid4().hex[:8]
        self.pending[rid] = time.time()
        self.busy_until = time.time() + 60
        self._ov("state", "thinking")
        self._ov("user", text)
        if self.chat:
            self.chat.task(True)
        self.log(f"  ⌨ {text}")
        return self._send(t="utter", id=rid, app=self.app, text=text)

    def typing(self, text: str, app: str = "") -> None:
        """채팅창에 쓰는 중인 글 (Enter 전). 중계기는 이걸로 화면+글을 미리 읽고, 손이 멈추면 미리 생각해 둔다.
        실행은 Enter(utter_text) 뒤에만 한다. 빈 글 = 지웠음."""
        if self.connected.is_set():
            self._send(t="typing", text=text, app=app or self.app, ts=time.time())

    def compose(self, app: str = "") -> None:
        """채팅 입력칸에 들어옴: 중계기가 지금 화면을 고정하고 미리 읽어 둔다 (첫 글자 전에 그림 읽기를 끝냄)."""
        if self.connected.is_set():
            self._kick.set()  # 최신 화면 한 장 먼저
            self._send(t="compose", app=app or self.app, ts=time.time())

    def blur(self) -> None:
        """입력칸을 떠남 (보내지 않고): 고정한 화면을 풀어 줌."""
        if self.connected.is_set():
            self._send(t="typing", text="", blur=True, ts=time.time())

    def _stop_file_loop(self, path: str):
        """시험 실행기용 멈춤: 이 파일이 생기면 지우고 멈춘다 (SendInput 으로 보낸 Esc 는 keyguard 가 일부러 무시함)."""
        while True:
            time.sleep(0.3)
            if os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    continue
                self.log("  ■ 멈춤 (실행기 신호)")
                self.stop()

    def stop(self):
        self._drop_acts()  # 아직 안 한 동작은 버림
        self._send(t="stop")
        if self.chat:
            self.chat.task(False)

    def _hold(self):
        """사용자가 일시정지했거나 채팅창에 쓰는 중이면 키보드·마우스를 쓰지 않고 기다린다."""
        if not self.chat:
            return
        shown = False
        while True:
            why = self.chat.hold_reason()
            if not why:
                break
            if not shown:
                self.log(f"  [잠깐 멈춤: {why}]")
                self._ov("state", "paused", why)
                shown = True
            time.sleep(0.1)
        if shown:
            self._ov("state", "working")

    def _ov(self, fn: str, *a):
        """동반자에 알림 (없으면 무시)."""
        if self.overlay:
            try:
                getattr(self.overlay, fn)(*a)
            except Exception:  # noqa: BLE001
                pass

    def _window_to_line_xy(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        """ui_find 의 '그 창' 기준 0~1000 → 클릭 줄의 좌표계(화면 모드면 모니터 기준 0~1000).
        2026-12-21: 바꾸지 않아 최대화 창에서 20px 어긋나 SolidCraft 확인 단추를 못 누름."""
        import ctypes
        import ctypes.wintypes as wt_

        wr = wt_.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(wr))
        sx = wr.left + x / 1000 * (wr.right - wr.left)
        sy = wr.top + y / 1000 * (wr.bottom - wr.top)
        fr = getattr(self, "_frame_rect", None)
        if VIEW == "screen" and fr:
            return round((sx - fr[0]) / (fr[2] - fr[0]) * 1000), round((sy - fr[1]) / (fr[3] - fr[1]) * 1000)
        return x, y

    def _screen_xy(self, hwnd: int, nx: int, ny: int) -> tuple[int, int]:
        import ctypes
        import ctypes.wintypes as wt

        fr = getattr(self, "_frame_rect", None)
        if VIEW == "screen" and fr:  # 모니터 전체를 봤으면 좌표도 그 모니터 기준
            return fr[0] + int(nx / 1000 * (fr[2] - fr[0])), fr[1] + int(ny / 1000 * (fr[3] - fr[1]))
        r = wt.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return r.left + int(nx / 1000 * (r.right - r.left)), r.top + int(ny / 1000 * (r.bottom - r.top))

    @property
    def busy(self) -> bool:
        return bool(self.pending) and time.time() < self.busy_until

    # ---- 중계기에서 온 것 ----
    def _on_message(self, m: dict):
        t = m.get("t")
        if _env.get("DEEPDIVE_DEBUG"):
            self.log("  [받음]", str({k: v for k, v in m.items() if k not in ("wav", "jpg")})[:200])
        if t == "hello":
            self.stream = bool(m.get("stream_audio"))
            if self.stream:
                self.log(f"  [늘 듣기 모드: {m.get('ears', '실시간 모델')}에 소리를 계속 보냄]")
        elif t == "heard":
            self._last_heard = time.time()
            rid = m.get("id", "")
            if rid and rid not in self.pending:  # 늘 듣는 모델이 스스로 잡은 지시
                self.pending[rid] = time.time()
                self.busy_until = time.time() + 30
                self._ov("state", "thinking")
            self.log(f"  👂 {m.get('text')}")
            if self.overlay and m.get("text"):
                self.overlay.user(m["text"])
            if self.chat:
                self.chat.task(True)
        elif t == "act" and _env.get("DEEPDIVE_TIMING") and getattr(self, "_t_did", 0):
            # 라운드 사이 시간: 동작 결과 → 다음 화면 전송 → 다음 동작 도착 (중계기 기다림 vs 두뇌 시간 구분용)
            now = time.time()
            tf = getattr(self, "_t_frame", 0)
            self.log(f"  ⏱ 결과→화면 {(tf - self._t_did) if tf else -1:.2f}s, 결과→다음 동작 {now - self._t_did:.2f}s")
            self._t_did = 0
            self._act_q().put(m)
        elif t == "act":
            self._end_handoff()
            # 받는 스레드를 막지 않게 한 줄씩 차례로 실행하는 일꾼에게 넘김 (일시정지 뒤에도 순서 그대로)
            self._act_q().put(m)
        elif t == "end":
            self.pending.pop(m.get("id", ""), None)
            if m.get("ignored"):  # 잡음·외침으로 보고 무시한 말: 완료 표시 없이 조용히 원래대로
                if not self.pending:
                    self._ov("state", "idle")
                return
            tm = m.get("timing") or {}
            nice = ", ".join(f"{k} {v:.2f}s" for k, v in tm.items())
            self.log(f"  (끝 {m.get('took', 0):.2f}s{'  ' + nice if nice else ''})")
            if not self.pending:
                self._ov("state", "idle" if m.get("cancelled") else "done")
                if self.chat:
                    self.chat.task(False)
        elif t == "director":
            self._director(m)
        elif t == "handoff":  # 사람 차례 (비밀번호·인증서 암호·OTP·보안문자): 화면·기록을 멈추고 기다림
            self.handoff = True
            txt = str(m.get("text", "")) or "직접 입력해 주세요"
            self.log(f"  ✋ 사람 차례: {txt}")
            self._ov("bot", txt)
            if self.chat:
                self.chat.on_handoff_done = self._handoff_done
                self.chat.handoff(txt)
        elif t == "watch":
            if m.get("fired"):
                self.log(f"  👁 봤어요: {m['fired']}")
            ws_ = m.get("watches") or []
            self.log("  👁 지켜보는 중: " + (" / ".join(ws_) if ws_ else "(없음)"))
            if self.overlay:
                self.overlay.status(("지켜보는 중: " + ", ".join(ws_)) if ws_ else "지켜보기 끝")
        elif t == "error":
            self.log("  중계기 오류:", m.get("message"))
            self._ov("state", "error", "잘 안 됐어요: " + str(m.get("message", ""))[:60])
        elif t == "stopped":
            self._end_handoff()
            self.pending.clear()
            self._drop_acts()
            self.log("  [멈춤]")
            self._ov("state", "idle")
            self._ov("bot", "멈췄어요")
            if self.chat:
                self.chat.task(False)
                self.chat.say("멈췄어요")

    def _focus_window(self, words: str) -> str:
        """focus <제목 단어>: 이미 떠 있는 앱 창을 맨 앞으로 (Alt+Tab·검색창 대신, 2026-12-21).
        제목에 단어가 모두 들어간(대소문자 무시) 최상위 창 중 최소화 안 된 것, 그다음 위쪽(Z순서) 것."""
        import ctypes
        import drive

        ws = [w.lower() for w in words.strip('"').split() if w]
        if not ws:
            return "focus needs a window name"
        me = os.getpid()
        u = ctypes.windll.user32
        hits = [(h, t) for h, (t, p) in _top_windows().items()
                if p != me and all(w in t.lower() for w in ws)]
        if not hits:
            return f"no window with '{words}'"
        q = " ".join(ws)
        # 최소화 안 된 것 > 제목이 딱 그 이름 > 그 이름으로 시작(앱 본창; 'X - Chrome' 같은 탭 제목보다 우선) > 위쪽 Z순서
        hits.sort(key=lambda ht: (bool(u.IsIconic(ht[0])), ht[1].lower().strip() != q, not ht[1].lower().startswith(ws[0])))
        hw, title = hits[0]
        try:
            drive.front(hw)
            time.sleep(0.25)
            if u.GetForegroundWindow() != hw:
                drive.front(hw)
                time.sleep(0.25)
        except Exception as e:  # noqa: BLE001
            return f"could not focus {title}: {e}"
        self.target_hwnd = hw
        self._hw, self._hw_t = hw, time.time()
        ok = u.GetForegroundWindow() == hw
        return f"focused {title}" + ("" if ok else " (Windows kept another window in front)")

    def _director(self, m: dict):
        """감독(목표 모드) 메시지 표시: 쓰는 중인 지시는 타자 치듯, 나머지는 상태 한 줄."""
        st = m.get("state", "")
        if st == "typing":
            line, col = "감독 ✎ " + str(m.get("text", "")), ""
        elif st == "start":
            line, col = "🎯 목표: " + str(m.get("goal", "")), "#7fd4a0"
            self._gid = m.get("gid")  # 지금 목표 번호 (예전 목표의 늦은 '끝'을 거르려고)
            self.log(f"  🎯 목표 시작: {m.get('goal', '')}")
            REC.start_goal(str(m.get("goal", "")))
            if self.chat:
                self.chat.task(True)
        elif st == "sent":
            line, col = "감독 → 딥다이브: " + str(m.get("text", "")), "#7fb8e0"
            self.log(f"  🎬 감독 지시: {m.get('text', '')}")
            REC.instruct(str(m.get("text", "")))
        elif st == "plan":  # 감독 체크리스트: 채팅창에 보이고 학습 기록에 남김
            steps = [x for x in (m.get("steps") or []) if isinstance(x, dict)]
            REC.plan(steps)
            if self.chat:
                self.chat.plan(_plan_text(steps))
            return
        elif st == "label":  # 이전 감독 지시가 받아들여졌나(ok) 되풀이됐나(redo): 학습 기록용
            REC.label(str(m.get("prev", "")), str(m.get("prev_text", "")))
            return
        elif st == "interject":
            line, col = "감독 ✋ " + str(m.get("text", "")), "#f0a040"
            self.log(f"  ✋ 감독 끼어듦: {m.get('text', '')}")
            REC.instruct(str(m.get("text", "")))
            if self.overlay:
                self.overlay.user("감독: " + str(m.get("text", ""))[:80])
        elif st == "end" and (m.get("superseded") or (m.get("gid") is not None and m.get("gid") != getattr(self, "_gid", None))):
            self.log(f"  (지난 목표의 종료 알림은 버림: gid {m.get('gid')})")
            return
        elif st == "end":
            line, col = f"🎯 목표 끝 ({m.get('steps', '?')}단계)", "#7fd4a0"
            self.log(f"  🎯 목표 끝 ({m.get('steps', '?')}단계)")
            if self.chat:
                self.chat.task(False)
        else:  # working / done / stuck
            mark = {"working": "…", "done": "✓", "stuck": "⚠"}.get(st, "·")
            bits = [str(m[k]) for k in ("say", "next") if m.get(k)]
            line, col = f"감독 {mark} " + " · ".join(bits), ("#e07070" if st == "stuck" else "")
            self.log(f"  🎬 감독 {st}: {' | '.join(bits)}"[:300])
        if self.chat:
            self.chat.director(line, col)
        if self.overlay and st in ("sent", "stuck"):
            self.overlay.status(line[:60])

    def _act_q(self):
        q = getattr(self, "_aq", None)
        if q is None:
            import queue as _queue

            q = self._aq = _queue.Queue()

            def worker():
                while True:
                    m = q.get()
                    try:
                        self._act(m)
                    except Exception as e:  # noqa: BLE001
                        self.log("  동작 오류:", e)

            threading.Thread(target=worker, daemon=True).start()
        return q

    def _drop_acts(self):
        q = getattr(self, "_aq", None)
        while q is not None and not q.empty():
            try:
                q.get_nowait()
            except Exception:  # noqa: BLE001
                break

    def _act(self, m: dict):
        line = m.get("line", "")
        result, image = "ok", None
        head = line.split(None, 1)[0].lower() if line.strip() else ""
        if head not in ("say", "confirm") and m.get("id") != "notice":
            self._ov("state", "working")
        if head not in ("say", "confirm", "mark", "clear", "ui"):
            self._hold()  # 사용자 키보드와 딥다이브 키보드를 나눔: 쓰는 중이면 기다림
        try:
            if head == "confirm":
                mm = __import__("re").match(r'confirm\s+"?(.*?)"?\s*(\d+)?\s*$', line)
                text, secs = (mm.group(1), int(mm.group(2) or 10)) if mm else (line[7:], 10)
                result = self.overlay.confirm(text, secs) if self.overlay else "go"
                self.log(f"  ❔ {text} → {result}")
            elif head == "mark":
                p_ = line.split()
                hwnd = self.window_for(self.app)
                if hwnd and len(p_) >= 4:
                    x, y = self._screen_xy(hwnd, int(p_[2]), int(p_[3]))
                    self._ov("mark", "circle", x, y, 44)
                    self.log(f"  ◯ {m.get('target', line)}")
            elif head == "clear":
                self._ov("clear")
            elif head in ("click_ui", "click_ui2"):
                hwnd = self.window_for(self.app)
                found = tools.ui_find(hwnd, line.split(None, 1)[1] if " " in line else "") if hwnd else None
                if not found:
                    result = "no UI element with that name; call ui to see the names"
                else:
                    x, y, nm, kind = found
                    x, y = self._window_to_line_xy(hwnd, x, y)
                    self._execute(f"{'double_click' if head == 'click_ui2' else 'click'} {x} {y}", f"{kind} {nm}", hwnd)
                    result = f"clicked {kind.removesuffix('Control')} '{nm}' at ({x}, {y})"
            elif head == "set_ui":  # set_ui <이름> = <값>: 이름 칸을 눌러 전부 고르고 값 입력 (한 번에)
                hwnd = self.window_for(self.app)
                body = line.split(None, 1)[1] if " " in line else ""
                name, _, value = body.partition("=")
                name, value = name.strip(), value.strip()
                value = value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value
                found = tools.ui_find(hwnd, name, fields_only=True) if hwnd and name and _ else None
                if not _:
                    result = "use: set_ui <field name> = <value>"
                elif not found:
                    result = f"no UI element named '{name}'; call ui to see the names"
                else:
                    x, y, nm, kind = found
                    x, y = self._window_to_line_xy(hwnd, x, y)
                    self._execute(f"click {x} {y}", f"{kind} {nm}", hwnd)
                    import drive
                    time.sleep(0.08)
                    drive.key("ctrl+a")
                    drive.type_text(value)
                    time.sleep(0.12)
                    got = tools.ui_value(hwnd, nm)  # 넣은 값을 다시 읽어 확인 (따로 ui 안 불러도 됨)
                    ok = tools.same_value(value, got)
                    mark = "" if ok else " (MISMATCH)" if ok is False else " (could not read back)"
                    self.log(f"  ▶ 칸 채움: {nm} = {value} → {got}{mark}")
                    result = f"set {kind.removesuffix('Control')} '{nm}' = {value} → {got}{mark}"
            elif head == "focus":
                result = self._focus_window(line[5:].strip())
                self.log(f"  🪟 {result}")
            elif head == "see":
                result, image = _see_file(line[3:].strip())
                self.log(f"  👁 {line[3:].strip()} → {result}")
            elif head == "python":
                before = _top_windows()
                result = tools.run_python(line.split("\n", 1)[1] if "\n" in line else "", self.log)
                # 코드가 창을 띄웠으면(탐색기 등) 앞으로: 안 그러면 Windows 가 뒤에 띄워 모델이 못 봄 (실사용 2026-12-21)
                result = self._focus_opened(before, result, wait=1.5, title_change=False)
            elif head == "open":
                before = _top_windows()
                result = tools.open_thing(line[4:].strip(), self.log)
                self.watch_opened(line[4:].strip())
                result = self._focus_opened(before, result)
            else:
                hwnd = self._target()
                if not hwnd and VIEW == "screen":  # 화면 전체 모드: 대상 앱이 없으면 지금 맨 앞 창
                    hwnd = __import__("ctypes").windll.user32.GetForegroundWindow()
                    if self.chat and self.chat.is_ours(hwnd):  # 채팅창에는 절대 키를 보내지 않음
                        hwnd = self.chat.last_target
                if not hwnd:
                    result = f"the app window ({self.app}) is not open"
                elif head == "ui":
                    result = tools.ui_list(hwnd, line[2:].strip(), self.log)
                else:
                    self._execute(line, m.get("target", ""), hwnd)
        except Exception as e:  # noqa: BLE001
            self.log("  실행 오류:", e)
            result = f"error: {e}"
        REC.action(line, m.get("target", ""), result, str(m.get("act", "")))
        if m.get("act"):
            extra = {"image": image} if image else {}
            self._send(t="did", act=m["act"], result=result, **extra)
            if _env.get("DEEPDIVE_TIMING"):
                self._t_did, self._t_frame = time.time(), 0
        self._kick.set()  # 동작 결과 화면을 바로 보냄

    def _focus_opened(self, before: dict, result: str, wait: float = 6, title_change: bool = True) -> str:
        """open 이 띄운 창(새 최상위 창, 없으면 앞에 나온 창)을 앞으로 올리고 그 창을 대상으로 고정.
        같은 앱 창이 여러 개여도(예: 옛 메모장) 방금 연 창에 키·클릭이 가게 (실사용 2026-12-21)."""
        import ctypes

        import drive

        u = ctypes.windll.user32
        hw, deadline = 0, time.time() + wait
        while time.time() < deadline:
            me = os.getpid()  # 딥다이브 자신의 창(채팅·막대·Tk 숨은 창)은 '연 창'이 아님
            new = [h for h, (_t, p) in _top_windows().items() if h not in before and p != me]
            if new:
                hw = new[0]
                break
            fg = u.GetForegroundWindow()
            if title_change and time.time() > deadline - 4.5 and fg in before and not (self.chat and self.chat.is_ours(fg)) \
                    and before[fg][0] != _top_windows().get(fg, ("",))[0]:
                hw = fg  # 새 창 없이 기존 창(브라우저 새 탭 등) 제목이 바뀜
                break
            time.sleep(0.15)
        if not hw:
            return result
        time.sleep(0.3)
        try:
            drive.front(hw)
        except Exception:  # noqa: BLE001
            pass
        self.target_hwnd = hw
        self._hw, self._hw_t = hw, time.time()
        title = _top_windows().get(hw, ("?",))[0]
        self.log(f"  [연 창을 앞으로: {title[:50]}]")
        return (result + "\n" if not title_change else "") + f"opened {title} (focused; type without clicking)"

    def _target(self) -> int:
        """지금 조작할 창: open 으로 연 창이 살아 있으면 그 창, 아니면 앱 이름으로 찾은 창."""
        import ctypes

        hw = getattr(self, "target_hwnd", 0)
        if hw and ctypes.windll.user32.IsWindow(hw):
            return hw
        self.target_hwnd = 0
        return self.window_for(self.app)

    def watch_opened(self, what: str):
        """open 으로 띄운 앱을 대상으로 (주소면 기본 브라우저 = chrome 으로 봄)."""
        w = what.lower()
        app = "chrome" if w.startswith(("http", "www.")) or "chrome" in w else w.split()[0].removesuffix(".exe")
        time.sleep(1.0)
        self.watch(app)

    def _say_q(self):
        import queue
        import threading

        if getattr(self, "_sq", None) is None:
            self._sq = queue.Queue()

            def run():
                while True:
                    t = self._sq.get()
                    try:
                        self.speak(t)
                    except Exception:  # noqa: BLE001
                        pass
            threading.Thread(target=run, daemon=True).start()
        return self._sq

    def _execute(self, line: str, said: str, hwnd: int):
        head = line.split(None, 1)[0].lower()
        if head == "say":
            text = line[3:].strip().strip('"')
            self.log(f"  🔊 {text}")
            self._ov("bot", text)
            if self.chat:
                self.chat.say(text)
            if self.speak:
                self._say_q().put(text)  # 말은 따로 줄 세워 읽음: 다음 동작이 말 끝을 기다리지 않게 (중계기 FAST)
            return
        if self.drive:
            self._drive(line, head, said, hwnd)
        else:
            self._background(line, head, said, hwnd)

    def _drive(self, line: str, head: str, said: str, hwnd: int):
        """진짜 마우스·키보드 (Freefall Drive 모드). 사용자가 마우스를 움직이면 멈춘다."""
        import drive

        fly = self.overlay.fly if self.overlay else None
        try:
            if VIEW != "screen" or head not in ("click", "double_click", "drag"):
                import ctypes

                fg = ctypes.windll.user32.GetForegroundWindow()
                if not (fg and fg != hwnd and _pid(fg) == _pid(hwnd)):
                    # 같은 앱의 대화상자(다른 이름으로 저장 등)가 앞이면 그대로 둠: 본창을 올리면 키가 사라짐 (실사용 2026-12-21)
                    drive.front(hwnd)  # 화면 전체 모드의 클릭은 진짜 마우스로 그 자리를 누르니 앱을 따로 앞으로 안 꺼냄
            if head in ("click", "double_click"):
                p = line.split()
                x, y = self._screen_xy(hwnd, int(p[1]), int(p[2]))
                # 떠 있는 동반자·알약은 클릭 동안 투과: 날아와 대상 칸 위에 떠 있어도 그 아래 앱이 눌림
                through = _floating_overlays()
                with _ClickThrough(through):
                    own = _own_window_at(x, y)
                if own:  # 딥다이브 채팅창·멈춤 막대 자체는 절대 누르지 않음 (2026-12-21: 손 보조가 멈춤을 누름)
                    self.log(f"  ⛔ 자기 창이라 안 누름: {line}   ← {said}")
                    raise RuntimeError("refused: that point is on DeepDive's own window (chat/stop bar); click the target app instead")
                with _ClickThrough(through):
                    drive.click(x, y, double=head == "double_click", on_plan=fly)
                self.log(f"  ▶ {line}   ← {said}")
            elif head == "drag":
                p = line.split()
                x1, y1 = self._screen_xy(hwnd, int(p[1]), int(p[2]))
                x2, y2 = self._screen_xy(hwnd, int(p[3]), int(p[4]))
                drive.drag(x1, y1, x2, y2, on_plan=fly)
                self.log(f"  ▶ 끌기 {line}   ← {said}")
            elif head == "type":
                text = line[4:].strip()
                text = text[1:-1] if len(text) >= 2 and text[0] == text[-1] == '"' else text
                text = _unescape_newlines(text)
                drive.type_text(text)
                self.log(f"  ▶ 입력: {text}")
            elif head == "key":
                import ctypes

                u = ctypes.windll.user32
                fg0 = u.GetForegroundWindow()
                if not drive.key(line[3:].strip()):
                    self.log("  (모르는 키)", line)
                else:
                    self.log(f"  ▶ {line}")
                    # 단축키가 창을 띄우면(Ctrl+S 저장 창 등) 뜰 때까지 기다림: 빠른 길은 다음 줄을 곧바로 보내서
                    # 창이 뜨기 전 키가 본문에 들어갔음 (실사용 2026-12-21). 창이 안 바뀌면 최대 0.8초만 기다림
                    combo = line[3:].strip().lower()
                    if "+" in combo or combo in ("enter", "return", "esc", "escape", "f12"):
                        t_end = time.time() + (1.5 if "+" in combo else 0.8)
                        while time.time() < t_end and u.GetForegroundWindow() == fg0:
                            time.sleep(0.05)
                        if u.GetForegroundWindow() != fg0:
                            time.sleep(0.35)  # 새 창이 입력을 받을 준비
            elif head == "scroll":
                drive.scroll(hwnd, (line.split() + ["down"])[1], on_plan=fly)
                self.log(f"  ▶ {line}")
        except drive.UserTookOver:
            time.sleep(0.4)
            if self.chat and (self.chat.hold_reason() or self._cursor_on_chat()):
                # 사용자가 채팅창·멈춤 막대로 가려고 마우스를 움직인 것: 멈추지 말고 기다렸다가 다시
                self.log("  [채팅창 쪽으로 마우스 이동 - 기다렸다 다시]")
                deadline = time.time() + 120
                while time.time() < deadline and (self.chat.hold_reason() or self._cursor_on_chat()):
                    time.sleep(0.15)
                self._hold()
                try:
                    self._drive(line, head, said, hwnd)
                except drive.UserTookOver:
                    pass
                return
            self.log("  [마우스를 움직여서 멈춤]")
            self._ov("state", "paused", "마우스를 만져서 멈췄어요")
            self.stop()

    def _cursor_on_chat(self) -> bool:
        import ctypes
        import ctypes.wintypes as wt

        u = ctypes.windll.user32
        p = wt.POINT()
        u.GetCursorPos(ctypes.byref(p))
        hw = ctypes.WINFUNCTYPE(wt.HWND, wt.POINT)(("WindowFromPoint", u))(p)
        root = u.GetAncestor(hw, 2) if hw else 0
        return bool(self.chat and root and self.chat.is_ours(root))

    def _background(self, line: str, head: str, said: str, hwnd: int):
        """창에 직접 신호 (진짜 마우스는 그대로). 가려진 창에도 된다."""
        if head == "key" and "+" in line:
            tools.key_combo(hwnd, line[3:].strip())
            self.log(f"  ▶ {line}")
            return
        if head in ("click", "double_click") and self.overlay:
            p = line.split()
            x, y = self._screen_xy(hwnd, int(p[1]), int(p[2]))
            self.overlay.move_click(x, y, double=head == "double_click")
        if head == "click" and self.app == "chrome" and ("tab" in said.lower() or "탭" in said):
            # 크롬은 탭에 보낸 클릭 신호를 무시함(측정) → 화면 요소로 그 탭을 직접 선택
            import ground

            p = line.split()
            sx, sy = self._screen_xy(hwnd, int(p[1]), int(p[2]))
            ground.keep_fresh(hwnd, max_age=5)
            name = ground._select_tab(hwnd, sx, sy)
            if name:
                self.log(f"  ▶ 탭 선택: {name}")
                return
        omni.execute([line], hwnd)
        self.log(f"  ▶ {line}" + (f"   ← {said}" if head in ("click", "double_click") else ""))
