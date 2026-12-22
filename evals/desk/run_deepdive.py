"""딥다이브로 데스크 과제 실행: 채팅창에 사람처럼 지시를 쓰고 Enter → 끝날 때까지 → tasks.py 채점기로 채점.

usage: python run_deepdive.py <ptt 폴더> [과제 번호...]   (번호 없으면 1~19 전부)
기록: runs/deepdive_<날짜>.jsonl 한 줄에 과제 하나
  {task, mode, ok, secs, actions, brain_calls, interventions, first_act, note}
과제마다 setup_desk.reset(hwp=False) 로 입력을 되돌리고, 과제가 연 창(메모장·한글·계산기·탐색기)은 닫는다.
크롬 탭은 사용자 창이라 그대로 둔다.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PTT = sys.argv[1]
sys.path[:0] = [HERE, PTT]
import drive  # noqa: E402
import setup_desk  # noqa: E402
from tasks import TASKS  # noqa: E402

u = ctypes.windll.user32
LOG = os.path.join(setup_desk.DESK, "deepdive_run.log")
TIMEOUT = float(os.environ.get("DESK_TIMEOUT", "240"))
GOAL = os.environ.get("DESK_GOAL") == "1"  # 목표 모드: 감독이 단계를 나눠 끝까지 (끝 표시 = '목표 끝')
DONE = "목표 끝" if GOAL else "(끝 "
RUN_T0 = time.time()
CLAUSE = re.compile(r"(어서|아서|해서|고|고서|면서|다음에|후에|뒤에|,)$")


def wins() -> dict:
    out = {}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if u.IsWindowVisible(h):
            t = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, t, 256)
            c = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(h, c, 64)
            p = wt.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            if t.value:
                out[h] = (t.value, c.value, p.value)
        return True
    u.EnumWindows(cb, 0)
    return out


def fg_title() -> str:
    t = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(u.GetForegroundWindow(), t, 256)
    return t.value


def log() -> str:
    try:
        return open(LOG, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def human_type(text: str) -> None:
    """사람처럼: 낱말마다 조금, 마디(…해서/…고/,) 끝마다 쉼."""
    words = text.split(" ")
    for i, w in enumerate(words):
        drive.type_text(w + (" " if i < len(words) - 1 else ""))
        time.sleep(0.18)
        if CLAUSE.search(w) and not re.search(r"(라고|하고|이고)$", w):
            time.sleep(0.75)


def close_new(before: dict) -> None:
    """과제가 새로 띄운 창 정리. 메모장·한글은 저장 묻는 창이 뜨므로 프로세스째 끔 (과제 전에 없던 pid 만).
    계산기·탐색기는 창만 닫음. 크롬은 탭이 모두 과제가 여는 쪽인 새 창만 닫음."""
    old_pids = {v[2] for v in before.values()}
    for h, (t, c, p) in wins().items():
        if h in before:
            continue
        if (c == "Notepad" or c.startswith("Hwp") or t.endswith("한글")) and p not in old_pids:
            subprocess.run(["taskkill", "/PID", str(p), "/F"], capture_output=True)
        elif c == "CabinetWClass" or "계산기" in t:
            u.PostMessageW(h, 0x0010, 0, 0)
        elif c == "Chrome_WidgetWin_1" and t.endswith("Chrome"):  # 과제 중 새로 열렸고, 탭이 모두 과제 쪽일 때만
            try:
                import chrome_tabs
                if chrome_tabs.only_task_tabs(h):
                    u.PostMessageW(h, 0x0010, 0, 0)
            except Exception as e:  # noqa: BLE001
                print("크롬 창 확인 실패:", e, flush=True)


def _hwp_pids() -> set[int]:
    """한컴 한글(Hwp.exe)과, PDF 저장 뒤 저절로 뜨는 한컴 PDF 보기(Hpdf.exe: 출력 폴더를 잡고 있음)."""
    pids: set[int] = set()
    for exe in ("Hwp.exe", "Hpdf.exe"):
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"], capture_output=True,
                             text=True, encoding="mbcs", errors="replace").stdout
        pids |= {int(x.split('","')[1]) for x in out.splitlines() if x.startswith(f'"{exe}')}
    return pids


def kill_new_hwp(keep: set[int]) -> None:
    """과제·채점기가 띄우고 남긴 한글(창 없는 것 포함)만 닫음. 실행 전부터 있던 것(사용자 것)은 그대로."""
    for pid in _hwp_pids() - keep:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    t0 = time.time()
    while _hwp_pids() - keep and time.time() - t0 < 10:  # 닫힌 프로세스가 목록에서 사라질 때까지
        time.sleep(0.3)
    if keep or _hwp_pids():  # 사용자가 쓰던 한글이 떠 있으면 자동 저장 파일은 건드리지 않음
        return
    # 강제로 닫으면 다음에 한글을 켤 때 '비정상 종료 - 불러옴/취소' 창이 떠서 다음 과제를 막음:
    # 이 실행이 시작된 뒤 생긴 자동 저장 파일만 (지우지 않고) 옮겨 둠
    time.sleep(0.5)
    dest = os.path.join(os.path.dirname(setup_desk.DESK), "desk_hwp_autosave")
    os.makedirs(dest, exist_ok=True)
    # tempfile.gettempdir() 은 이 PC 의 TMPDIR(다른 프로그램이 넣음)을 따라가서 못 씀. 한글은 TEMP 를 씀
    for f in glob.glob(os.path.join(os.environ["TEMP"], "Hwp*", "*.asv")):
        if os.path.getmtime(f) >= RUN_T0:
            shutil.move(f, os.path.join(dest, f"{int(time.time() * 1000)}_{os.path.basename(f)}"))


def main() -> None:
    sel = [int(x) for x in sys.argv[2:]] or sorted(TASKS)
    os.makedirs(os.path.join(HERE, "runs"), exist_ok=True)
    rec = os.path.join(HERE, "runs", f"deepdive_{datetime.date.today():%Y%m%d}.jsonl")
    keep_hwp = _hwp_pids()
    setup_desk.reset(hwp=True)
    kill_new_hwp(keep_hwp)
    stop_file = os.path.join(setup_desk.DESK, "STOP_GOAL")  # 이 파일을 만들면 클라이언트가 중계기에 stop
    if os.path.exists(stop_file):
        os.remove(stop_file)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", DEEPDIVE_TIMING="1", DEEPDIVE_STOP_FILE=stop_file)
    logf = open(LOG, "w", encoding="utf-8")
    proc = subprocess.Popen([os.path.join(PTT, ".venv", "Scripts", "python.exe"), "-u", "ptt.py", "--live", "--no-mic"],
                            cwd=PTT, env=env, stdout=logf, stderr=subprocess.STDOUT)
    srv = None
    try:
        t0 = time.time()
        while time.time() - t0 < 40 and "중계기 연결됨" not in log():
            time.sleep(0.5)
        chat = None
        for _ in range(60):  # 채팅창이 뜰 때까지
            time.sleep(0.5)
            c = [h for h, v in wins().items() if v[0] == "딥다이브"]
            if c:
                chat = c[0]
                break
        if chat is None:
            raise SystemExit("chat window never appeared")
        time.sleep(1)
        if 22 in sel:  # 연습용 로그인 페이지 (127.0.0.1 전용)
            srv = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "login_test_server.py")])
        for n in sel:
            text, check, cat = TASKS[n]
            pause = os.path.join(setup_desk.DESK, "PAUSE")
            while os.path.exists(pause):  # 과제 사이 쉼 (중계기 재시작 등): 이 파일을 지우면 이어감
                time.sleep(2)
            kill_new_hwp(keep_hwp)
            setup_desk.reset(hwp=False)
            before = wins()
            mark = len(log())
            r = wt.RECT()
            u.GetWindowRect(chat, ctypes.byref(r))
            drive.click((r.left + r.right) // 2, r.bottom - 28)
            time.sleep(0.3)
            human_type(("목표: " + text) if GOAL else text)
            time.sleep(0.6)
            t_enter = time.time()
            drive.key("enter")
            def finished() -> bool:
                seg = log()[mark:]
                if GOAL:  # 이 과제의 '목표 시작' 뒤에 나온 '목표 끝'만 (앞 과제의 늦은 끝은 무시)
                    i = seg.find("목표 시작")
                    return i >= 0 and DONE in seg[i:]
                return DONE in seg
            while time.time() - t_enter < TIMEOUT and not finished():
                time.sleep(0.3)
            secs = time.time() - t_enter
            timed_out = not finished()
            if timed_out:  # 시간 초과: 멈춤 신호 파일 (흉내 낸 Esc 는 keyguard 가 무시해서 못 씀)
                open(stop_file, "w").close()
                if GOAL:  # 감독이 목표를 정말 끝낼 때까지 기다림 (다음 과제와 섞이지 않게)
                    t_stop = time.time()
                    while time.time() - t_stop < 60 and log()[mark:].count("목표 끝") < 1:
                        time.sleep(0.5)
            time.sleep(2.5)
            seg = log()[mark:]
            m = None if GOAL else re.search(r"\(끝 ([\d.]+)s(.*?)\)", seg)
            tm = dict(re.findall(r"(\w+) ([\d.]+)s", m.group(2))) if m else {}
            said = " ".join(re.findall(r"🔊 (.*)", seg))
            ctx = {"said": said, "windows": wins(), "fg": fg_title(), "t_start": t_enter}
            try:
                ok, note = check(ctx)
            except Exception as e:  # noqa: BLE001
                ok, note = False, f"채점 오류: {e!r}"
            kept = os.path.join(os.path.dirname(setup_desk.DESK), "desk_kept", time.strftime("%Y%m%d_%H%M%S") + f"_t{n}")
            if os.listdir(setup_desk.OUT):  # 다음 과제가 출력 폴더를 비우니, 나중에 눈으로 볼 수 있게 복사해 둠
                shutil.copytree(setup_desk.OUT, kept)
            row = dict(task=n, mode="deepdive_goal" if GOAL else "deepdive", cat=cat, ok=bool(ok), secs=round(float(m.group(1)) if m else secs, 2),
                       actions=seg.count("▶"), brain_calls=len([k for k in tm if k.startswith("round")]),
                       interventions=0, first_act=float(tm["first_act"]) if "first_act" in tm else None,
                       timed_out=timed_out, note=(note + ("  (시간 초과)" if timed_out else ""))[:200],
                       start_ts=round(t_enter, 1), end_ts=round(time.time(), 1), goal=(("목표: " + text) if GOAL else text))
            print(json.dumps(row, ensure_ascii=False), flush=True)
            with open(rec, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            close_new(before)
            time.sleep(2)
            kill_new_hwp(keep_hwp)
    finally:
        proc.kill()
        if srv:
            srv.kill()


if __name__ == "__main__":
    main()
