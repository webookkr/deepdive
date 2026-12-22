"""드라이버 자동 점검: 판을 돌리기 전에 몇 초 안에 기본 기능을 확인한다 (마우스·키보드 안 씀, 2026-12-21).

오늘 20분짜리 판을 날리고서야 찾은 버그들을 미리 잡는다:
  1. 이름 클릭 위치(click_ui) 가 실제 요소 중심과 맞나 (창 기준 → 모니터 기준 변환)
  2. 떠 있는 동반자·알약이 클릭을 막지 않나 (클릭 동안 투과)
  3. 없는 앱 열기가 오류 창 없이 실패를 돌려주나
  4. 진짜 마우스 감시 훅이 걸렸나
  5. 학습 기록이 써지나

    python driver_selftest.py [--app solidcraft]   → 마지막 줄 'SELFTEST OK' 또는 'SELFTEST FAIL: ...', 실패면 종료 코드 1
--app 으로 지정한 앱(창 제목 일부)이 열려 있으면 그 창의 요소로 1번을 잰다. 없으면 1번은 건너뜀.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT = os.environ.get("DEEPDIVE_CLIENT_DIR", os.path.join(HERE, ".."))
sys.path.insert(0, CLIENT)

u32 = ctypes.windll.user32
fails: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    print(f"  {'OK  ' if ok else 'FAIL'} {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        fails.append(name)


def find_window(part: str) -> int:
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def each(h, _l):
        b = ctypes.create_unicode_buffer(512)
        u32.GetWindowTextW(h, b, 512)
        if u32.IsWindowVisible(h) and not u32.IsIconic(h) and part.lower() in b.value.lower():
            hits.append(h)
        return True

    u32.EnumWindows(each, 0)
    return hits[0] if hits else 0


def t_click_ui(live, tools, app: str):
    hwnd = find_window(app) if app else 0
    if not hwnd:
        print(f"  skip click_ui 위치 ('{app}' 창 없음)")
        return
    import uiautomation as auto

    mon = live._monitor_at_cursor(hwnd) if hasattr(live, "_monitor_at_cursor") else (0, 0, 1920, 1080)
    c = live.LiveClient.__new__(live.LiveClient)
    c._frame_rect = mon
    # 진짜 요소 중심(UIA)과, click_ui 가 실제로 누를 화면 점을 비교
    names = []
    with auto.UIAutomationInitializerInThread():
        for el, _d in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=12):
            nm = (el.Name or "").strip()
            b = el.BoundingRectangle
            if nm and el.ControlTypeName == "ButtonControl" and b.right - b.left > 8 and b.bottom - b.top > 8:
                names.append((nm, ((b.left + b.right) / 2, (b.top + b.bottom) / 2)))
            if len(names) >= 5:
                break
    if not names:
        print("  skip click_ui 위치 (단추 없음)")
        return
    worst = 0.0
    for nm, (tx, ty) in names:
        f = tools.ui_find(hwnd, nm)
        if not f:
            continue
        lx, ly = c._window_to_line_xy(hwnd, f[0], f[1])
        sx, sy = c._screen_xy(hwnd, lx, ly)
        worst = max(worst, abs(sx - tx), abs(sy - ty))
    check("click_ui 위치 = 요소 중심", worst <= 4, f"최대 오차 {worst:.0f}px ({len(names)}개)")
    # 같은 이름의 라벨(Text)과 칸(Edit/ComboBox)이 있으면 칸을 골라야 함
    pairs = {}
    with auto.UIAutomationInitializerInThread():
        for el, _d in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=30):
            nm = (el.Name or "").strip()
            if nm:
                pairs.setdefault(nm, set()).add(el.ControlTypeName)
    shared = [n for n, k in pairs.items() if "TextControl" in k and k & set(tools.INTERACTIVE)][:6]
    wrong = [n for n in shared if (tools.ui_find(hwnd, n) or (0, 0, "", "TextControl"))[3] == "TextControl"]
    if shared:
        check("click_ui 라벨 말고 칸 고름", not wrong, f"{len(shared)}쌍, 틀림 {wrong}")


def t_overlay(live):
    import overlay

    ov = overlay.Overlay()
    ov.state("working", "점검")
    time.sleep(1.2)
    fl = live._floating_overlays()
    blocked = through = 0
    for h in fl:
        r = (ctypes.c_long * 4)()
        u32.GetWindowRect(h, r)
        x, y = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
        if x < -50 or y < -50:
            continue
        if live._own_window_at(x, y):
            blocked += 1
            with live._ClickThrough(fl):
                through += 0 if live._own_window_at(x, y) else 1
    check("동반자 클릭 투과", bool(fl) and through == blocked, f"떠 있는 창 {len(fl)}, 막던 곳 {blocked}, 투과 {through}")


def t_open_silent(tools):
    before = _own_windows()
    res = tools.open_thing("없는앱_딥다이브점검_xyz")
    time.sleep(1.0)
    new = _own_windows() - before
    check("없는 앱 열기: 오류 창 없음", res.startswith("error") and not new, f"결과 '{res[:40]}', 새 창 {len(new)}")


def _own_windows() -> set:
    pid = os.getpid()
    out = set()

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def each(h, _l):
        p = wt.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and u32.IsWindowVisible(h):
            out.add(h)
        return True

    u32.EnumWindows(each, 0)
    return out


def t_mouse_hook(drive):
    check("진짜 마우스 감시 훅", bool(drive._real.get("ok")))


def t_trace():
    import trace_rec

    d = tempfile.mkdtemp(prefix="dd_selftest_")
    r = trace_rec.Recorder()
    trace_rec.ROOT = d
    r.start_goal("점검")
    r.frame_sent(b"x", {"w": 1, "h": 1})
    r.action("key s", "", "ok", "a1")
    r.frame_sent(b"y", {})
    files = sorted(os.listdir(r.dir))
    check("학습 기록 쓰기", files == ["00001_post.jpg", "00001_pre.jpg", "trace.jsonl"], ",".join(files))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default="")
    a = ap.parse_args()
    t0 = time.time()
    import drive
    import live
    import tools

    print("드라이버 점검")
    for fn, args in ((t_click_ui, (live, tools, a.app)), (t_overlay, (live,)), (t_open_silent, (tools,)),
                     (t_mouse_hook, (drive,)), (t_trace, ())):
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001
            check(fn.__name__, False, repr(e)[:120])
    dt = time.time() - t0
    if fails:
        print(f"SELFTEST FAIL: {', '.join(fails)} ({dt:.1f}s)")
        sys.exit(1)
    print(f"SELFTEST OK ({dt:.1f}s)")


if __name__ == "__main__":
    main()
