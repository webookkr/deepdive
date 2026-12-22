"""Freefall 음성 도우미 (Windows).

기본: 상시 듣기. 말이 끝나면(0.7초 조용) 바로 받아쓰기 -> 실행. 실행 중에도 다음 말을 계속 받아 차례로 처리.
대상 앱: 마지막으로 앞에 있던 앱(이 도우미 창, 터미널, 탐색기는 제외).

  python ptt.py              # 상시 듣기, background 모드(대상 앱 하나만 실제 조작)
  python ptt.py --ptt        # F9 누르고 있는 동안만 녹음
  python ptt.py --dry-run    # 계획만 보여주고 아무것도 누르지 않음
  python ptt.py --file x.wav --app notepad   # wav 파일로 한 번 시험
F9(상시 듣기에서): 듣기 일시정지/재개 / Esc 두 번: Freefall 작업 중지 / Ctrl+C: 도우미 종료
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import ctypes
import ctypes.wintypes as wt
import io
import os
import queue
import re
import subprocess
import sys
import threading
import time
import wave
import winsound

import numpy as np
import requests

# 받아쓰기: 워크스테이션(faster-whisper large-v3, GPU1, Tailscale 안) 우선.
# 워크스테이션이 GPU 두 장 모드로 바뀌면 꺼질 수 있어 이 PC whisper로 자동 대체.
WHISPER_REMOTE_URL = "https://<home-server>.<tailnet>:8444/v1/audio/transcriptions"
WHISPER_URL = "http://127.0.0.1:8178/v1/audio/transcriptions"
REMOTE_RETRY_S = 60  # 워크스테이션이 안 되면 이만큼 이 PC whisper만 쓰다가 다시 시도
_remote_down_until = 0.0
BRAIN_URL = "ws://127.0.0.1:8765/v1/session"
# 훑어보기 전용 brain (max_turns 8): 스크롤하며 여러 번 보고 세거나 파악할 때
BRAIN_LOOK_URL = "ws://127.0.0.1:8766/v1/session"
LOOK_WORDS = re.compile(r"세어|세 ?줘|몇 ?개|몇 ?건|파악|전부|전체|끝까지|훑어|다 ?읽|요약|정리해")
LOOK_RULES = (
    " (규칙: 받아쓰기라 단어가 조금 틀릴 수 있음. 아무것도 click/type/press 하지 말고 scroll만 쓸 것."
    " 첫 차례에는 세지 말고 scroll 500 500 0 -30000 한 줄로 페이지 맨 위로 올라간 뒤 다음 차례부터 시작."
    " 매 차례 먼저 say로 '지금까지 N개'처럼 누적 결과를 적고(이게 기억 메모), 그다음 scroll 한 번만 해서 새 화면을 볼 것."
    " scroll 명령은 한 차례에 하나만, 거리는 화면 대부분만큼 크게(예: scroll 500 500 0 800). 앞 화면과 겹친 항목은 다시 세지 말 것."
    " 게시판이면 글 제목 줄 하나가 글 1개."
    " 새 화면이 앞 화면과 같거나 페이지 맨 아래(댓글창·푸터·페이지 번호)가 보이면 끝: say로 최종 답 한두 문장 하고 done.)"
)
FREEFALL = r"C:\Program Files\Freefall\bin\freefall-windows.exe"
HOTKEY = "f9"
RATE = 16_000
FRAME = 480  # 30 ms
MIN_SECONDS = 0.4
SILENCE_END = 0.5  # 이만큼 쉬면 한 구절로 보고 바로 실행 (0.3초는 문장이 토막 나 오인식이 잦음)
MAX_SECONDS = 6  # 쉬지 않고 길게 말해도 6초마다 끊어 바로 실행
CONTEXT_SECONDS = 20  # 이 안에 한 앞 지시들은 맥락으로 함께 보냄
# 음성 지시 뒤에 붙이는 규칙 (background 모드에서 막히는 동작을 피하게)
RULES = (
    " (규칙: 이번 지시만 딱 한 번 실행하고 done. 받아쓰기라 단어가 조금 틀릴 수 있음."
    " 1) 질문(몇 개야, 뭐야, 알려줘 등)이면 아무것도 누르거나 type하지 말고 say로 한국어 한두 문장 답."
    " 2) '눌러/클릭/열어/들어가/선택' 지시면 화면에서 그 말과 가장 비슷한 링크·버튼·탭을 click."
    " 비슷한 게 없으면 say로 '못 찾았어요'라고만 하고 done. 이때 절대 type이나 press return 하지 말 것."
    " 3) '써/입력/적어' 지시일 때만 type. 입력칸 클릭이나 press #N 포커스 없이 커서 위치에 바로."
    " type 글자 안에 \\n 금지. 줄 바꾸라는 말이 있을 때만 press return 딱 한 번, 그 외 press return 금지.)"
)
PREROLL = 10  # 말 시작 전 300 ms 포함
REFUSED = {
    "windowsterminal", "applicationframehost", "explorer", "python", "pythonw",
    "conhost", "powershell", "pwsh", "cmd", "openconsole", "searchhost", "shellexperiencehost",
    "startmenuexperiencehost", "freefall-windows", "claude",
}
# whisper가 잡음에서 지어내는 흔한 문장 (정확히 이 말뿐이면 버림)
HALLUCINATION_EXACT = {
    "감사합니다", "고맙습니다", "네", "아", "음", "끝", "자막", "시청해주셔서 감사합니다",
    "구독과 좋아요 부탁드립니다", "MBC 뉴스 이덕영입니다", "다음 영상에서 만나요", "안녕히 계세요",
}
HALLUCINATION_PARTS = ("시청해주셔서", "구독과 좋아요", "MBC 뉴스", "자막 제공", "다음 영상에서")
MIN_LOGPROB = -0.3  # whisper 확신도: 잡음 -0.19~-0.67, 합성 음성 -0.01~-0.06 (측정)
REPEAT_SECONDS = 3  # 같은 말이 이 안에 또 오면 버림 (일부러 다시 말한 건 살리려고 짧게)
# 받아쓰기 단어 힌트 (크롬을 크룸/클름으로, 탭을 청력으로 듣는 것 방지)
VOCAB = "크롬, 메모장, 탭, 새 탭, 주소창, 엣지, 웨일, 카톡, 한글, 엑셀, 검색, 클릭, 스크롤."
# 말에 앱 이름이 나오면 그 앱으로 보냄. (들리는 말들, 실행 파일 이름)
APP_WORDS = [
    (("크롬", "크룸", "클름", "크럼", "chrome", "구글 크롬"), "chrome"),
    (("메모장", "메모창", "메모 장", "노트패드", "notepad"), "notepad"),
    (("엣지", "edge"), "msedge"),
    (("웨일", "whale"), "whale"),
    (("카톡", "카카오톡"), "KakaoTalk"),
    (("한글", "hwp"), "Hwp"),
    (("엑셀", "excel"), "EXCEL"),
]

SPEAK_UNTIL = 0.0
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


def disable_quick_edit() -> None:
    """콘솔 창을 클릭하면 '선택' 모드가 되어 프로그램 전체가 멈춘다. 그 기능을 끈다."""
    h = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
    mode = wt.DWORD()
    if kernel32.GetConsoleMode(h, ctypes.byref(mode)):
        # ENABLE_QUICK_EDIT_MODE(0x40) 끄기, ENABLE_EXTENDED_FLAGS(0x80) 켜기
        kernel32.SetConsoleMode(h, (mode.value & ~0x40) | 0x80)


def tidy_windows() -> None:
    """도우미·brain 콘솔 창이 조작할 앱(크롬 등) 위를 덮으면 스크롤·클릭이
    그 창으로 가서 막힌다(off_target_window). 도우미 창은 보조 모니터 왼쪽 아래
    작은 크기로 옮기고, brain 창들은 최소화한다."""
    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    works = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
    def mon(hm, _dc, _r, _l):
        mi = MI(); mi.cbSize = ctypes.sizeof(MI)
        user32.GetMonitorInfoW(hm, ctypes.byref(mi))
        works.append((mi.dwFlags & 1, mi.rcWork))
        return True

    user32.EnumDisplayMonitors(None, None, mon, 0)
    if not works:
        return
    others = [r for p, r in works if not p]
    w, h = 720, 380
    if others:  # 보조 모니터 왼쪽 아래
        r = others[0]
        x, y = r.left, r.bottom - h
    else:  # 모니터 하나면 주 모니터 오른쪽 아래
        r = works[0][1]
        x, y = r.right - w, r.bottom - h
    me = kernel32.GetConsoleWindow()
    if me:
        user32.ShowWindow(me, 9)
        user32.SetWindowPos(me, 0, x, y, w, h, 0x0014)  # NOZORDER|NOACTIVATE
    # brain 콘솔(cmd /K brain.cmd, brain_look.cmd) 최소화
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='cmd.exe'\" | "
             "Where-Object CommandLine -match 'freefall\\\\brain(_look)?\\.cmd' | ForEach-Object ProcessId"],
            capture_output=True, text=True, timeout=10,
        ).stdout.split()
        pids = {int(p) for p in out if p.isdigit()}
    except Exception:  # noqa: BLE001
        pids = set()
    if not pids:
        return

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum(hw, _l):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hw, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hw):
            user32.ShowWindow(hw, 6)  # SW_MINIMIZE
        return True

    # 콘솔 창은 conhost가 그리지만 소유 pid는 cmd로 잡힌다
    user32.EnumWindows(enum, 0)


def foreground_app() -> tuple[str, str]:
    """(실행 파일 이름(확장자 없음), 창 제목) of the window in front."""
    hwnd = user32.GetForegroundWindow()
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, title, 512)
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    name = ""
    if h:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            name = os.path.splitext(os.path.basename(buf.value))[0]
        kernel32.CloseHandle(h)
    return name, title.value


class TargetTracker(threading.Thread):
    """마지막으로 앞에 있던 '조작해도 되는' 앱을 기억한다."""

    def __init__(self):
        super().__init__(daemon=True)
        self.app, self.title = "", ""

    def run(self):
        while True:
            name, title = foreground_app()
            if name and name.lower() not in REFUSED:
                if name != self.app:
                    print(f"  [대상 앱 -> {name}: {title[:40]}]")
                self.app, self.title = name, title
            time.sleep(0.25)


def to_wav(samples: np.ndarray) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.astype(np.int16).tobytes())
    return out.getvalue()


CLIPS_DIR = r"D:\freefall\clips"  # 받아쓰기 비교용 실제 녹음 (구절마다 wav + 받아쓴 글)


def save_clip(wav: bytes, text: str, took: float) -> None:
    """나중에 다른 받아쓰기 모델과 비교하려고 구절 녹음과 결과를 남긴다."""
    try:
        os.makedirs(CLIPS_DIR, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        with open(os.path.join(CLIPS_DIR, name + ".wav"), "wb") as f:
            f.write(wav)
        with open(os.path.join(CLIPS_DIR, "log.tsv"), "a", encoding="utf-8") as f:
            f.write(f"{name}\t{took:.2f}\t{text}\n")
    except OSError:
        pass


def transcribe(wav: bytes, prompt: str = "") -> str:
    """받아쓴 글. 확신도가 낮으면(잡음) 빈 글."""
    t = time.time()
    data = {
        # json: verbose_json(확신도)보다 1.4초 빠름. 확신도는 잡음 "감사합니다."에도 -0.00이라 못 씀 (측정)
        "response_format": "json", "language": "ko", "temperature": "0",
    }
    if prompt:  # 단어 힌트(VOCAB)는 넣지 않음: 잡음에서 그 단어를 지어내고 느려짐 (측정)
        data["prompt"] = prompt
    global _remote_down_until
    j = None
    where = "PC"
    if time.time() >= _remote_down_until:
        try:
            r = requests.post(WHISPER_REMOTE_URL, files={"file": ("speech.wav", wav, "audio/wav")},
                              data=data, timeout=4)
            r.raise_for_status()
            j, where = r.json(), "WS"
        except Exception as e:  # noqa: BLE001
            _remote_down_until = time.time() + REMOTE_RETRY_S
            print(f"  (워크스테이션 받아쓰기 안 됨 - {REMOTE_RETRY_S}초간 이 PC whisper 사용: {str(e)[:60]})")
    if j is None:
        r = requests.post(WHISPER_URL, files={"file": ("speech.wav", wav, "audio/wav")}, data=data, timeout=120)
        r.raise_for_status()
        j = r.json()
    text = j.get("text", "").strip()
    segs = j.get("segments") or []
    lp = min((s.get("avg_logprob", 0.0) for s in segs), default=0.0)
    took = time.time() - t
    print(f"  받아쓰기[{where}] {took:.1f}초: {text!r}")
    save_clip(wav, f"[{where}] {text}", took)
    if segs and lp < MIN_LOGPROB:
        print("  (확신도 낮음 - 잡음으로 보고 무시)")
        return ""
    return text


def looks_real(text: str) -> bool:
    t = re.sub(r"[^\w\s]", "", text).strip()  # 기호 제거: "*끝*" -> "끝"
    if len(t.replace(" ", "")) < 2 or t in HALLUCINATION_EXACT:
        return False
    return not any(h in text for h in HALLUCINATION_PARTS)


FRONT_WORDS = ("위로", "앞으로", "띄워", "올려", "보여줘", "켜줘", "꺼내")
# 이런 말이 있으면 창 올리기가 아니라 페이지 안 동작(스크롤 등) -> Freefall로 보냄
NOT_FRONT_WORDS = ("스크롤", "페이지", "내려", "맨 위", "맨위", "끝까지", "글", "탭", "클릭", "눌러", "써", "입력")


def bring_to_front(exe: str) -> bool:
    """exe의 가장 위 창을 맨 앞으로. 없으면 실행. Freefall 없이 바로 처리."""
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = kernel32.OpenProcess(0x1000, False, pid.value)
            if h:
                buf = ctypes.create_unicode_buffer(1024)
                size = wt.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    if os.path.splitext(os.path.basename(buf.value))[0].lower() == exe.lower():
                        found.append(hwnd)
                kernel32.CloseHandle(h)
        return True

    user32.EnumWindows(enum, 0)
    if not found:
        # 창이 없으면 실행하되 오류 창은 띄우지 않음 (이름만으로 실패하면 Windows 오류 창이
        # 우리 프로세스 소유로 떠서 딥다이브가 못 누르고 막힘: 2026-12-21 실측)
        import tools
        target = tools._resolve_app(exe)
        if target and tools._shell_open(target):
            print(f"  ▶ {exe} 실행")
            return True
        return False
    hwnd = found[0]  # EnumWindows는 위에 있는 창부터
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # 다른 프로세스 창을 앞으로: 앞 창의 입력 스레드에 잠깐 붙어서 넘겨받음
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None)
    me = kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(me, fg_tid, True)
    user32.keybd_event(0x12, 0, 0, 0)  # Alt 살짝 (전경 잠금 해제)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003)  # TOPMOST, 크기·위치 유지
    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0003)  # NOTOPMOST (계속 위에 붙어 있지 않게)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.AttachThreadInput(me, fg_tid, False)
    time.sleep(0.15)
    ok = user32.GetForegroundWindow() == hwnd
    print(f"  ▶ {exe} 창을 맨 앞으로 {'완료' if ok else '실패'}")
    return ok


def local_command(text: str) -> bool:
    """AI 없이 바로 할 수 있는 말이면 처리하고 True."""
    exe = app_in_text(text)
    if (exe and any(w in text for w in FRONT_WORDS) and not any(w in text for w in NOT_FRONT_WORDS)
            and len(text.strip(" .")) <= 20):
        return bring_to_front(exe)
    return False


def app_in_text(text: str) -> str:
    low = text.lower()
    for words, exe in APP_WORDS:
        if any(w in low for w in words):
            return exe
    return ""


def speak(text: str) -> None:
    """Windows 한국어 음성으로 읽기 (기다리지 않음)."""
    global SPEAK_UNTIL
    SPEAK_UNTIL = time.time() + 1.5 + 0.12 * len(text)  # 읽는 동안 마이크 무시 (자기 목소리 방지)
    safe = text.replace("'", "''")
    subprocess.Popen(
        ["powershell", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
         f" $s.Rate=2; $s.Speak('{safe}')"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def run_freefall(text: str, app: str, dry_run: bool, brain: str = BRAIN_URL) -> None:
    cmd = [FREEFALL, "--brain", brain, "--text", text, "--seconds", "90", "--yes"]
    if dry_run:
        cmd += ["--mode", "dry-run"]
        if app:
            cmd += ["--private", app]
    else:
        cmd += ["--mode", "background", "--private", app]
    t = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if "capture:" in p.stdout + p.stderr and not any(l.startswith("c_") for l in p.stdout.splitlines()):
        # 탭 미리보기 카드 같은 잠깐 뜨는 창 때문에 캡처가 실패할 때가 있음 -> 한 번 더
        print("  (화면 캡처 실패 - 0.7초 뒤 다시 시도)")
        time.sleep(0.7)
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    says = []
    for line in (p.stdout + p.stderr).splitlines():
        if line.startswith("say:"):
            said = line[4:].strip()
            says.append(said)
            print(f"  🔊 {said}")
        elif line.startswith(("error", "stopped")) or "error" in line.lower():
            print("   ", line)
    n = sum(1 for l in p.stdout.splitlines() if l.startswith("c_"))
    if p.returncode == 0:
        status = "완료"
    elif n and "denied" not in p.stdout + p.stderr:
        status = "실행함(화면 변화 확인 못함)"
    else:
        status = f"실패(코드 {p.returncode})"
    print(f"  ▶ {status} - 동작 {n}개, {time.time() - t:.1f}초")
    if says:  # 훑어보기의 중간 메모('지금까지 N개')는 읽지 않고 마지막 답만 소리로
        speak(says[-1])


def handle(text: str, app: str, dry_run: bool, brain: str = BRAIN_URL) -> None:
    if not text:
        print("  (들린 말이 없습니다)")
        return
    if not dry_run and (not app or app.lower() in REFUSED):
        print(f"  대상 앱이 없습니다. 메모장 같은 앱을 한 번 클릭해 앞에 두세요.")
        return
    mark = " (훑어보기)" if brain == BRAIN_LOOK_URL else ""
    print(f"  ▶ [{app}]{mark} {text.split(' (규칙:')[0]}")
    run_freefall(text, app, dry_run, brain)


SCROLL_WORDS = re.compile(r"스크롤|페이지|화면")
# (말, scroll 명령의 dy). 음수 = 위로. gemma가 '올려'를 아래로 하는 일이 있어 도우미가 정해 준다.
SCROLL_DIRS = [
    (re.compile(r"맨 ?위|처음|꼭대기"), -30000),
    (re.compile(r"맨 ?아래|맨 ?밑|끝까지|마지막"), 30000),
    (re.compile(r"올려|위로|업"), -360),
    (re.compile(r"내려|아래로|밑으로|다운"), 360),
]


def _app_windows(exe: str) -> list[int]:
    """exe의 보이는 최상위 창들 (큰 것부터)."""
    found: list[tuple[int, int]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = kernel32.OpenProcess(0x1000, False, pid.value)
            if h:
                buf = ctypes.create_unicode_buffer(1024)
                n = wt.DWORD(1024)
                kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
                kernel32.CloseHandle(h)
                if os.path.splitext(os.path.basename(buf.value))[0].lower() == exe.lower():
                    r = wt.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(r))
                    found.append(((r.right - r.left) * (r.bottom - r.top), hwnd))
        return True

    user32.EnumWindows(enum, 0)
    return [h for _, h in sorted(found, reverse=True)]


def local_scroll(exe: str, dy: int) -> bool:
    """대상 앱의 페이지 영역에 휠 신호를 직접 보낸다 (모델 없이 즉시).
    Freefall 백그라운드 스크롤은 크롬이 무시함(측정): 크롬은 페이지 위젯
    Chrome_RenderWidgetHostHWND(가장 큰 것 = 본문, 옆 패널 제외)에 보내야 움직인다."""
    wins = _app_windows(exe)
    if not wins:
        return False
    top = wins[0]
    kids: list[tuple[int, int, wt.RECT]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum(h, _):
        if user32.IsWindowVisible(h):
            c = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, c, 128)
            if c.value in ("Chrome_RenderWidgetHostHWND", "Edit", "RichEditD2DPT", "RICHEDIT50W"):
                r = wt.RECT()
                user32.GetWindowRect(h, ctypes.byref(r))
                kids.append(((r.right - r.left) * (r.bottom - r.top), h, r))
        return True

    user32.EnumChildWindows(top, enum, 0)
    if kids:
        _, target, r = max(kids, key=lambda k: k[0])
    else:
        target, r = top, wt.RECT()
        user32.GetWindowRect(top, ctypes.byref(r))
    x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    notches = max(1, min(abs(dy) // 120, 200))
    delta = 120 if dy < 0 else -120  # 양수 delta = 위로
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    for _ in range(notches):
        user32.PostMessageW(target, 0x020A, (delta & 0xFFFF) << 16, ((y & 0xFFFF) << 16) | (x & 0xFFFF))
        time.sleep(0.01)
    return True


def scroll_dy(text: str) -> int:
    """단순 스크롤 지시면 dy(음수=위), 아니면 0."""
    if not SCROLL_WORDS.search(text) or re.search(r"세어|몇 ?개|파악|찾아|클릭|눌러|써|입력", text):
        return 0
    for pat, dy in SCROLL_DIRS:
        if pat.search(text):
            return dy
    return 0


def scroll_task(text: str) -> str:
    """'크롬 스크롤 올려봐' 같은 단순 스크롤이면 정확한 명령 한 줄 지시, 아니면 ''."""
    if not SCROLL_WORDS.search(text) or re.search(r"세어|몇 ?개|파악|찾아|클릭|눌러|써|입력", text):
        return ""
    for pat, dy in SCROLL_DIRS:
        if pat.search(text):
            return (f"scroll 500 500 0 {dy}  ← 이 명령 한 줄만 그대로 실행하고 done."
                    " 다른 명령(say, click, type, press)은 쓰지 말 것.")
    return ""


def rules_for(text: str) -> tuple[str, str]:
    """훑어보기 지시면 (규칙, 훑어보기 brain), 아니면 (기본 규칙, 기본 brain)."""
    if LOOK_WORDS.search(text) and not scroll_task(text):
        return LOOK_RULES, BRAIN_LOOK_URL
    return RULES, BRAIN_URL


class Pipeline:
    """녹음 조각 -> 받아쓰기 -> 실행. 실행은 한 번에 하나씩 순서대로."""

    def __init__(self, tracker: TargetTracker, dry_run: bool):
        self.tracker, self.dry_run = tracker, dry_run
        self.busy = False
        self.stt_busy = False
        self.audio_q: queue.Queue = queue.Queue()
        self.cmd_q: queue.Queue = queue.Queue()
        self.recent: dict[str, float] = {}
        self.spoken_app = self.spoken_base = ""
        self.live = None  # --live: 소리를 받아쓰기 없이 워크스테이션 중계기로 (live.py)
        threading.Thread(target=self._stt, daemon=True).start()
        threading.Thread(target=self._exec, daemon=True).start()

    def submit(self, samples: np.ndarray, app: str):
        if self.live is not None:
            target = self.target_for("", app)
            if target and self.live.utter(to_wav(samples), target):
                print(f"  → 라이브 [{target}]")
                return
            print("  (라이브 중계기 안 됨 - 기존 경로로)")
        self.audio_q.put((samples, app))

    def _stt(self):
        last = ""
        while True:
            samples, app = self.audio_q.get()
            self.stt_busy = True
            try:
                text = transcribe(to_wav(samples), last)
                if looks_real(text):
                    last = text
            except Exception as e:  # noqa: BLE001
                print("  받아쓰기 오류:", e)
                self.stt_busy = False
                continue
            now = time.time()
            key = text.strip(" .,!?~")
            if looks_real(text) and self.recent.get(key, 0) > now - REPEAT_SECONDS:
                print("  (방금과 같은 말 - 반복으로 보고 무시)")
            elif looks_real(text):
                self.recent[key] = now
                if self.busy or self.cmd_q.qsize():
                    print("  (실행 중 - 끝나면 바로 이어서)")
                self.cmd_q.put((text, app))
            elif text:
                print("  (잡음으로 보고 무시)")
            self.stt_busy = False

    def target_for(self, text: str, app_at_start: str) -> str:
        """말에 앱 이름이 있으면 그 앱(이후에도 유지). 다른 앱을 클릭하면 클릭한 앱."""
        named = app_in_text(text)
        if named:
            self.spoken_app, self.spoken_base = named, self.tracker.app
            return named
        if self.spoken_app and self.tracker.app == self.spoken_base:
            return self.spoken_app
        self.spoken_app = ""
        return app_at_start or self.tracker.app

    def _exec(self):
        history: list[tuple[float, str, str]] = []  # (시각, 지시, 앱)
        try:  # 위치 찾기 모델 미리 깨우기 + 크롬 탭 목록 미리 읽기 (첫 지시 3초 → 1초대)
            import ground
            ground.warmup()
            for h in _app_windows("chrome")[:1]:
                ground.warm_tabs(h)
        except Exception as e:  # noqa: BLE001
            print("  미리 준비 실패:", e)
        while True:
            text, app = self.cmd_q.get()
            app = self.target_for(text, app)
            if local_command(text):  # "메모장 위로 올려" 등은 AI 없이 바로
                history.append((time.time(), text, app))
                continue
            wins = _app_windows(app) if app else []
            if wins and app == "chrome":
                import ground
                ground.keep_fresh(wins[0])
                if ground.TAB_COUNT_RE.search(text):  # 탭 개수는 화면 요소로 정확히
                    n = ground.tab_count(wins[0])
                    if n is not None:
                        print(f"  🔊 탭은 {n}개입니다.")
                        speak(f"탭은 {n}개입니다.")
                        history.append((time.time(), text, app))
                        continue
            if wins and not scroll_dy(text) and not LOOK_WORDS.search(text):
                # 빠른 경로: 누르기·입력은 Freefall 없이 위치 찾기 모델 + 직접 실행 (~1.5초)
                import ground
                self.busy = True
                try:
                    done = ground.act(text, app, wins[0])
                except Exception as e:  # noqa: BLE001
                    print("  빠른 경로 오류:", e)
                    done = False
                finally:
                    self.busy = False
                if done:
                    history.append((time.time(), text, app))
                    continue
            if app and LOOK_WORDS.search(text) and not scroll_dy(text):
                # 세기·훑어보기: 도우미가 직접 스크롤하고 gemma는 화면 옮겨 적기만 (look.py)
                wins = _app_windows(app)
                if wins:
                    import look
                    print(f"  ▶ [{app}] (훑어보기) {text}")
                    self.busy = True
                    try:
                        ans = look.look(text, wins[0])
                        print(f"  🔊 {ans}")
                        speak(ans)
                    except Exception as e:  # noqa: BLE001
                        print("  훑어보기 오류:", e)
                    finally:
                        self.busy = False
                    history.append((time.time(), text, app))
                    continue
            dy = scroll_dy(text)
            if dy and app and local_scroll(app, dy):  # 단순 스크롤도 AI 없이 바로
                print(f"  ▶ [{app}] 스크롤 {'위로' if dy < 0 else '아래로'} ({abs(dy)}) - 바로 실행")
                history.append((time.time(), text, app))
                continue
            # 실행 중에 쌓인 같은 앱 구절은 한 번에 묶어 보낸다 (실행 1회 ~1초 절약)
            parts = [text]
            while True:
                try:
                    t2, a2 = self.cmd_q.get_nowait()
                except queue.Empty:
                    break
                if self.target_for(t2, a2) != app:
                    self.cmd_q.put((t2, a2))
                    break
                parts.append(t2)
            now = time.time()
            prev = [h for (ts, h, a) in history if a == app and now - ts < CONTEXT_SECONDS][-3:]
            joined = " ".join(parts)
            task = joined
            if prev:
                task = f"[이미 끝난 앞 지시(다시 하지 말 것): {' / '.join(prev)}] 이번 지시만: {joined}"
            rules, brain = rules_for(joined)
            st = scroll_task(joined) if len(parts) == 1 else ""
            if st:  # 단순 스크롤: 방향을 도우미가 정해 한 줄로 (맥락·규칙 없이)
                task, brain = st, BRAIN_URL
            else:
                task += rules
            history.append((now, joined, app))
            self.busy = True
            try:
                handle(task, app, self.dry_run, brain)
            except Exception as e:  # noqa: BLE001
                print("  실행 오류:", e)
            finally:
                self.busy = False


def start_keyguard(pipe: Pipeline):
    import keyguard

    chat = pipe.live.chat if pipe.live is not None else None

    def on_double_esc():
        if pipe.live is not None:
            pipe.live.stop()
            print("  [Esc 두 번 - 멈춤]")

    return keyguard.KeyGuard(on_double_esc=on_double_esc, ignore_when=(chat.is_focused if chat else None))


def has_mic() -> bool:
    try:
        import sounddevice as sd

        return sd.query_devices(kind="input") is not None
    except Exception:  # noqa: BLE001  (장치 없음, sounddevice 미설치, PortAudio 없음)
        return False


def chat_loop(pipe: Pipeline):
    """마이크 없이: 채팅창으로만 지시. Esc 두 번이나 ■ 멈춤으로 멈춘다."""
    start_keyguard(pipe)
    print("마이크 없이 채팅으로 지시합니다. 화면 아래 '딥다이브' 창에 쓰고 Enter.\n")
    while True:
        time.sleep(0.5)


def listen_loop(pipe: Pipeline, tracker: TargetTracker, sim: str | None = None):
    import keyboard
    import sounddevice as sd

    state = {"muted": False}

    def ov(fn, *a):
        if pipe.live is not None and pipe.live.overlay is not None:
            getattr(pipe.live.overlay, fn)(*a)

    def toggle(_e):
        state["muted"] = not state["muted"]
        ov("state", "paused" if state["muted"] else "idle", "듣기 멈춤 (F9)" if state["muted"] else "")
        winsound.Beep(440 if state["muted"] else 880, 120)
        print("  [듣기 일시정지]" if state["muted"] else "  [듣기 재개]")

    keyboard.on_press_key(HOTKEY, toggle, suppress=False)
    start_keyguard(pipe)  # Esc 두 번 = 멈춤. 사용자의 진짜 키만 (딥다이브가 보낸 키·채팅 입력은 무시)

    frames: queue.Queue = queue.Queue()

    def callback(indata, n, t, status):
        frames.put(indata[:, 0].copy())

    if sim:  # 시험: wav를 실제 말하는 속도로 흘려 넣음 (앞에 1초 무음)
        with wave.open(sim, "rb") as w:
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        data = np.concatenate([np.zeros(RATE, np.int16), data, np.zeros(RATE * 8, np.int16)])
        rng = np.random.default_rng(0)
        data = (data + rng.normal(0, 60, len(data))).astype(np.int16)  # 약한 바닥 소음

        def feeder():
            t0 = time.time()
            for i in range(0, len(data) - FRAME, FRAME):
                frames.put(data[i : i + FRAME])
                time.sleep(max(0, t0 + (i + FRAME) / RATE - time.time()))
            print("  [시험 음성 끝]")
            while not (pipe.audio_q.empty() and pipe.cmd_q.empty() and not pipe.busy and not pipe.stt_busy
                       and not (pipe.live and pipe.live.busy)):
                time.sleep(0.2)
            time.sleep(1)
            os._exit(0)

        threading.Thread(target=feeder, daemon=True).start()
        stream = contextlib.nullcontext()
    else:
        try:
            stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME, callback=callback)
        except Exception as e:  # noqa: BLE001  마이크가 없어도 켜 두고, 꽂히면 아래에서 이어 붙음
            print(f"  ※ 마이크를 못 찾았어요 ({e}). 꽂히면 저절로 듣기 시작합니다.")
            stream = contextlib.nullcontext()

    with stream:
        # 주변 소음 1초 재서 기준 잡기 (마이크가 없으면 기본값)
        noise = []
        for _ in range(33):
            try:
                noise.append(float(np.sqrt(np.mean(frames.get(timeout=2).astype(np.float32) ** 2))))
            except queue.Empty:
                break
        noise = noise or [0.0]
        thr = max(400.0, float(np.median(noise)) * 3.5)
        print(f"소음 기준 {np.median(noise):.0f} -> 말 감지 기준 {thr:.0f}. 말씀하세요.\n")
        if not sim and max(noise) < 3:
            # 완전한 무음: 마이크 음소거 버튼이 눌렸거나 USB 연결이 끊긴 상태
            print("  ※ 마이크에서 소리가 전혀 안 들어옵니다. 마이크 음소거 버튼·USB 연결을 확인한 뒤"
                  " 이 창을 닫고 딥다이브를 다시 실행하세요.\n")
            winsound.Beep(300, 400)

        pre = collections.deque(maxlen=PREROLL)
        speech: list[np.ndarray] = []
        loud_run = quiet = 0
        talking = False
        app_at_start = ""
        mic = {"stream": stream, "lost": 0.0}
        while True:
            try:
                f = frames.get(timeout=3)
            except queue.Empty:
                # 3초 동안 소리 조각이 하나도 안 옴 = 마이크 장치가 빠짐 (실사용 2026-12-18: K66 이 끊기자 '듣기'가 조용히 멈춤)
                if sim:
                    continue
                if not mic["lost"]:
                    mic["lost"] = time.time()
                    print("  ※ 마이크가 끊겼어요. 다시 꽂히면 저절로 이어서 듣습니다.")
                    ov("state", "error", "마이크가 끊겼어요")
                    winsound.Beep(300, 300)
                try:
                    mic["stream"].close()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    sd._terminate()  # 장치 목록을 새로 읽게 PortAudio 를 다시 띄움
                    sd._initialize()
                    s2 = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME, callback=callback)
                    s2.start()
                    mic["stream"] = s2
                except Exception:  # noqa: BLE001
                    continue
                continue
            if mic["lost"]:
                mic["lost"] = 0.0
                try:
                    name = sd.query_devices(kind="input")["name"]
                except Exception:  # noqa: BLE001
                    name = "?"
                print(f"  [마이크 다시 연결됨: {name}]")
                ov("state", "idle")
                winsound.Beep(880, 120)
            if pipe.live is not None and pipe.live.stream:
                # 늘 듣는 모델(MiniCPM-o)에 소리를 끊지 않고 보냄. 일시정지·내 목소리 읽는 중에는 무음으로
                quiet_now = state["muted"] or time.time() < SPEAK_UNTIL
                pipe.live.audio(np.zeros_like(f) if quiet_now else f)
            if state["muted"] or time.time() < SPEAK_UNTIL:
                pre.clear()
                if talking:
                    talking, speech, loud_run = False, [], 0
                continue
            rms = float(np.sqrt(np.mean(f.astype(np.float32) ** 2)))
            if not talking:
                pre.append(f)
                loud_run = loud_run + 1 if rms > thr else 0
                if loud_run >= 3:
                    talking, quiet = True, 0
                    speech = list(pre)
                    app_at_start = tracker.app
                    print("● 듣는 중...")
                    ov("state", "listening")
                continue
            speech.append(f)
            ov("level", min(1.0, rms / (thr * 4)))
            quiet = quiet + 1 if rms < thr * 0.7 else 0
            dur = len(speech) * FRAME / RATE
            if quiet * FRAME / RATE >= SILENCE_END or dur >= MAX_SECONDS:
                talking, loud_run = False, 0
                pre.clear()
                if dur - quiet * FRAME / RATE >= MIN_SECONDS:
                    pipe.submit(np.concatenate(speech), app_at_start)
                else:
                    ov("state", "idle")
                speech = []


def ptt_loop(pipe: Pipeline, tracker: TargetTracker):
    import keyboard
    import sounddevice as sd

    chunks: list[np.ndarray] = []
    state = {"rec": False, "app": ""}

    def callback(indata, n, t, status):
        if state["rec"]:
            chunks.append(indata[:, 0].copy())

    def on_press(_e):
        if state["rec"]:
            return
        state["app"] = tracker.app
        chunks.clear()
        state["rec"] = True
        winsound.Beep(880, 80)
        print(f"● 녹음 중... (대상: {state['app']})")

    def on_release(_e):
        if not state["rec"]:
            return
        state["rec"] = False
        winsound.Beep(660, 80)
        samples = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)
        if len(samples) >= RATE * MIN_SECONDS:
            pipe.submit(samples, state["app"])
        else:
            print("  너무 짧습니다.")

    keyboard.on_press_key(HOTKEY, on_press, suppress=False)
    keyboard.on_release_key(HOTKEY, on_release, suppress=False)
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", callback=callback):
        while True:
            time.sleep(0.2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ptt", action="store_true", help="F9 누르고 있는 동안만 녹음")
    ap.add_argument("--file", help="녹음 대신 이 wav로 한 번 시험")
    ap.add_argument("--app", help="--file 시험 때 대상 앱 (예: notepad)")
    ap.add_argument("--sim", help="마이크 대신 이 wav를 실시간으로 흘려 상시 듣기 시험")
    ap.add_argument("--live", nargs="?", const="default", help="라이브 모드: 화면을 계속 흘리고 소리를 중계기로 (주소 생략 가능)")
    ap.add_argument("--no-overlay", action="store_true", help="라이브 모드에서 동반자를 그리지 않음")
    ap.add_argument("--background", action="store_true", help="라이브 모드에서 진짜 마우스 대신 창에 신호만 보냄")
    ap.add_argument("--no-mic", action="store_true", help="마이크 없이 채팅창으로만 지시 (마이크가 없으면 저절로 이렇게 됨)")
    ap.add_argument("--no-chat", action="store_true", help="라이브 모드에서 채팅창을 띄우지 않음")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    disable_quick_edit()
    if not args.file:
        tidy_windows()

    if args.file:
        with open(args.file, "rb") as f:
            text = transcribe(f.read())
        app = app_in_text(text) or args.app or ""
        if text and not local_command(text):
            rules, brain = rules_for(text)
            handle(text + rules, app, args.dry_run, brain)  # 실제와 같은 규칙·대상 앱·brain
        return

    mic = not args.no_mic and has_mic()
    if args.ptt and not mic:
        print("마이크가 없어 F9 녹음 모드를 쓸 수 없습니다. --live 로 채팅을 쓰세요.")
        return

    tracker = TargetTracker()
    if not args.sim:
        tracker.start()
    pipe = Pipeline(tracker, args.dry_run)
    if args.live:
        import live

        pipe.live = live.LiveClient(
            live.RELAY_URL if args.live == "default" else args.live,
            window_for=lambda a: (_app_windows(a) or [None])[0],
            speak=speak,
            app_source=lambda: pipe.spoken_app or tracker.app or args.app or "",
            overlay=None if args.no_overlay else __import__("overlay").Overlay(),
            drive=not args.background,
        )
        if not args.no_chat:
            import chat

            live_ = pipe.live
            live_.chat = chat.ChatWindow(
                on_send=lambda t: live_.utter_text(t, tracker.app or args.app or ""),
                on_stop=live_.stop,
                title="딥다이브",
                on_typing=lambda t: live_.typing(t, tracker.app or args.app or ""),
                on_compose=lambda: live_.compose(tracker.app or args.app or ""),
                on_blur=live_.blur,
            )
        print(f"딥다이브 라이브 모드: {pipe.live.url}")
    mode = "dry-run (누르지 않음)" if args.dry_run else "background (대상 앱 실제 조작)"
    how = "F9 누르고 말하기" if args.ptt else ("상시 듣기 (F9: 일시정지/재개)" if mic else "채팅으로 지시 (마이크 없음)")
    print(f"딥다이브 - {how} / {mode}")
    if args.sim:
        print("마이크: (시험 - wav 사용)")
    elif mic:
        import sounddevice as sd

        print(f"마이크: {sd.query_devices(kind='input')['name']}")
    else:
        print("마이크: 쓰지 않음" + (" (--no-mic)" if args.no_mic else " (없음)") + (" - 채팅창으로 지시하세요" if args.live else ""))
    print("조작할 앱(예: 메모장)을 한 번 클릭해 두고 말하세요. 종료: Ctrl+C\n")
    try:
        if args.sim:
            if args.app:
                tracker.app = args.app
            listen_loop(pipe, tracker, args.sim)
        elif not mic:
            if not args.live:
                print("마이크가 없습니다. 채팅으로 쓰려면 --live 로 실행하세요.")
                return
            chat_loop(pipe)
        else:
            (ptt_loop if args.ptt else listen_loop)(pipe, tracker)
    except KeyboardInterrupt:
        print("종료")


if __name__ == "__main__":
    main()
