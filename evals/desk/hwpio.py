"""한글(HWP) 파일 만들기·읽기 (한컴오피스 COM, 평가 시작 파일과 채점용). 사람 화면에는 안 띄운다.

한글은 다른 프로그램이 파일을 열고 저장할 때마다 '접근 허용' 창을 띄운다.
이 창은 _auto_allow 가 눌러 준다 (평가 도구가 만든 파일만 다룸).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import threading

u32 = ctypes.windll.user32


def _hwp_pids() -> set[int]:
    import subprocess

    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Hwp.exe", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True, creationflags=0x08000000).stdout
    return {int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"Hwp.exe')}


def _auto_allow(stop: threading.Event):
    """한글 보안 확인 창(WPF, '접근 허용 / 모두 허용')을 찾아 '모두 허용'을 누른다.
    창 제목이 사용자 정의 글자+'글' 이라 제목으로는 못 찾고, Hwp.exe 의 HwndWrapper 창을 UI Automation 으로 본다."""
    import uiautomation as ua

    with ua.UIAutomationInitializerInThread():
        while not stop.is_set():
            pids = _hwp_pids()
            hits = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
            def top(h, _):
                p = wt.DWORD()
                u32.GetWindowThreadProcessId(h, ctypes.byref(p))
                c = ctypes.create_unicode_buffer(64)
                u32.GetClassNameW(h, c, 64)
                if p.value in pids and u32.IsWindowVisible(h) and c.value.startswith("HwndWrapper"):
                    hits.append(h)
                return True
            u32.EnumWindows(top, 0)
            for h in hits:
                try:
                    w = ua.ControlFromHandle(h)
                    b = w.ButtonControl(searchDepth=8, SubName="모두 허용")
                    if b.Exists(0.2, 0):
                        # Invoke 는 무시됨(측정): 진짜 클릭 한 번 후 커서를 제자리로
                        r = b.BoundingRectangle
                        old = wt.POINT()
                        u32.GetCursorPos(ctypes.byref(old))
                        u32.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
                        u32.mouse_event(2, 0, 0, 0, 0)
                        u32.mouse_event(4, 0, 0, 0, 0)
                        u32.SetCursorPos(old.x, old.y)
                except Exception as e:  # noqa: BLE001
                    if os.environ.get("HWPIO_DEBUG"):
                        print("auto_allow:", repr(e), flush=True)
            if os.environ.get("HWPIO_DEBUG"):
                print("auto_allow scan", len(pids), len(hits), flush=True)
            stop.wait(0.3)


class Hwp:
    def __init__(self, visible: bool = False):
        import pythoncom
        import win32com.client as wc

        pythoncom.CoInitialize()
        self._stop = threading.Event()
        threading.Thread(target=_auto_allow, args=(self._stop,), daemon=True).start()
        before = _hwp_pids()
        self.h = wc.gencache.EnsureDispatch("HWPFrame.HwpObject")
        self._mine = _hwp_pids() - before  # 이 객체가 띄운 한글 (Quit 해도 남아서 닫을 때 정리)
        try:
            self.h.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
        except Exception:  # noqa: BLE001  (모듈이 없으면 위의 자동 허용에 맡김)
            pass
        try:
            self.h.XHwpWindows.Item(0).Visible = visible
        except Exception:  # noqa: BLE001
            pass

    def close(self):
        import subprocess
        import time

        try:
            self.h.Clear(1)
            self.h.Quit()
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._stop.set()
            self.h = None
            time.sleep(0.5)
            for pid in self._mine & _hwp_pids():
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=0x08000000)

    # ---- 쓰기 ----
    def text(self, s: str):
        act = self.h.CreateAction("InsertText")
        p = act.CreateSet()
        act.GetDefault(p)
        p.SetItem("Text", s)
        act.Execute(p)

    def para(self, s: str = ""):
        if s:
            self.text(s)
        self.h.HAction.Run("BreakPara")

    def table(self, rows: list[list[str]]):
        h = self.h
        act = h.CreateAction("TableCreate")
        p = act.CreateSet()
        act.GetDefault(p)
        p.SetItem("Rows", len(rows))
        p.SetItem("Cols", len(rows[0]))
        p.SetItem("WidthType", 2)
        act.Execute(p)
        for i, row in enumerate(rows):
            for j, cell in enumerate(row):
                if cell:
                    self.text(cell)
                if not (i == len(rows) - 1 and j == len(row) - 1):
                    h.HAction.Run("TableRightCell")
        h.HAction.Run("Cancel")
        h.HAction.Run("MoveDocEnd")

    def save(self, path: str, fmt: str = "HWP"):
        self.h.SaveAs(os.path.abspath(path), fmt, "")

    # ---- 읽기 ----
    def open(self, path: str):
        if not self.h.Open(os.path.abspath(path), "HWP", "forceopen:true"):
            raise RuntimeError("열기 실패: " + path)

    def all_text(self) -> str:
        h = self.h
        h.InitScan(0x07, 0x0077)  # 본문+표 등 모든 글자
        out = []
        while True:
            state, t = h.GetText()
            if state in (0, 1):
                break
            out.append(t)
        h.ReleaseScan()
        return "".join(out)

    def table_cells(self, table_index: int = 0) -> list[list[str]]:
        """table_index 번째(0부터) 표의 칸 글자 [행][열]. 문서를 HTML 로 꺼내 표를 읽는다
        (칸 단위 선택 동작은 표 전체를 잡아서 못 씀, 측정 2026-12-21)."""
        import html
        import re

        doc = self.h.GetTextFile("HTML", "") or ""
        tables = re.findall(r"<table.*?</table>", doc, flags=re.S | re.I)
        if table_index >= len(tables):
            return []
        rows = []
        for tr in re.findall(r"<tr.*?</tr>", tables[table_index], flags=re.S | re.I):
            cells = re.findall(r"<td.*?>(.*?)</td>", tr, flags=re.S | re.I)
            rows.append([html.unescape(re.sub(r"<[^>]+>", "", c)).replace("\xa0", " ").strip() for c in cells])
        return rows

    def first_para_shape(self) -> dict:
        h = self.h
        h.HAction.Run("MoveDocBegin")
        h.HAction.Run("MoveSelParaEnd")
        act = h.CreateAction("CharShape")
        p = act.CreateSet()
        act.GetDefault(p)
        h.HAction.Run("Cancel")
        return {"bold": bool(p.Item("Bold")), "pt": round(p.Item("Height") / 100, 1)}
