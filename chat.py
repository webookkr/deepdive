"""딥다이브 채팅창: 마이크 없이 글로 지시하고, 일하는 동안 일시정지/계속/멈춤.

창 두 개 (모두 항상 위):
- 채팅창: 입력칸 + 딥다이브 말 + 상태. 사용자가 입력칸을 누르면 그때만 이 창이 앞으로 온다(글을 써야 하니까).
  Enter 를 누르면 보내고, 키보드를 원래 쓰던 창(대상 창)으로 바로 돌려준다 → 딥다이브 키가 채팅칸에 들어갈 일이 없다.
- 멈춤 막대: 일하는 동안만 보인다. WS_EX_NOACTIVATE 라 눌러도 포커스를 뺏지 않는다(딥다이브가 쓰던 창이 그대로 앞).

다른 스레드에서 불러도 된다 (Tk 는 자기 스레드에서만 돌고, 부탁은 큐로 넘긴다).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import queue
import threading
import time

u32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80, 0x08000000, 0x8
FONT = "맑은 고딕"
BG, FG, MUTED, ACCENT = "#1f2430", "#f2f2f2", "#9aa3b2", "#7aa2ff"


def _root_hwnd(widget) -> int:
    return u32.GetAncestor(widget.winfo_id(), 2) or widget.winfo_id()  # GA_ROOT


class ChatWindow:
    def __init__(self, on_send, on_pause=None, on_resume=None, on_stop=None, title="딥다이브", on_typing=None,
                 on_compose=None, on_blur=None):
        self.on_send, self.on_pause, self.on_resume, self.on_stop = on_send, on_pause, on_resume, on_stop
        self.on_typing = on_typing  # 쓰는 중인 글 (Enter 전에 두뇌가 미리 읽고 생각하게)
        self.on_compose, self.on_blur = on_compose, on_blur  # 입력칸에 들어옴(화면 미리 넣기) / 나감
        self.title = title
        self.on_handoff_done = None  # 사람 차례(로그인 비밀번호 등)가 끝났다고 누르면 부름
        self.paused = False
        self.running = False
        self.last_target = 0  # 사용자가 마지막으로 쓰던 (딥다이브 창이 아닌) 창
        self._q: queue.Queue = queue.Queue()
        self._hwnds: set[int] = set()
        self._chat_hwnd = 0
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(5)

    # ---- 다른 스레드에서 부르는 것 ----
    def say(self, text: str):
        self._q.put(("say", text))

    def status(self, text: str):
        self._q.put(("status", text))

    def director(self, text: str, color: str = ""):
        """감독(목표 모드) 줄: 감독이 지금 쓰는 지시·상태를 보여 줌. 빈 글이면 줄을 숨김."""
        self._q.put(("dir", (text, color)))

    def handoff(self, text: str):
        """사람 차례: 크게 보이고 '다 했어요' 단추를 띄움. 빈 글이면 닫음."""
        self._q.put(("handoff", text))

    def plan(self, text: str):
        """감독 체크리스트(✓ 끝 ▶ 지금 · 남음). 빈 글이면 숨김."""
        self._q.put(("plan", text))

    def task(self, running: bool):
        """일 시작/끝: 멈춤 막대를 보이거나 숨긴다."""
        self._q.put(("task", running))

    def is_focused(self) -> bool:
        """사용자가 지금 채팅창에 쓰는 중인가 (채팅창이 맨 앞)."""
        return bool(self._chat_hwnd) and u32.GetForegroundWindow() == self._chat_hwnd

    def is_ours(self, hwnd: int) -> bool:
        return hwnd in self._hwnds

    def hold_reason(self) -> str:
        """딥다이브가 지금 키보드·마우스를 쓰면 안 되는 이유 (없으면 '')."""
        if self.paused:
            return "일시정지"
        # 채팅창에 포커스만 남은 건 입력 중이 아님: 글이 남아 있거나 2초 안에 친 키가 있을 때만 멈춤
        # (Enter 뒤 돌려줄 창이 닫혀 포커스가 남으면 끝없이 멈췄음, 2026-12-21)
        if self.is_focused() and (getattr(self, "_has_text", False) or time.time() - getattr(self, "_last_key", 0) < 2):
            return "채팅 입력 중"
        return ""

    def give_back_focus(self):
        """키보드를 사용자가 쓰던 창으로 돌려준다 (채팅창이 앞일 때만 가능하고, 그때만 필요)."""
        self._has_text, self._last_key = False, 0
        hw = self.last_target
        if hw and u32.IsWindow(hw) and u32.IsWindowVisible(hw):
            u32.SetForegroundWindow(hw)

    # ---- Tk 스레드 ----
    def _run(self):
        import tkinter as tk

        root = tk.Tk()
        root.title(self.title)
        root.configure(bg=BG)
        root.attributes("-topmost", True)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        W, H = 560, 146
        x, y = (sw - W) // 2, sh - H - 70
        root.geometry(f"{W}x{H}+{x}+{y}")
        root.resizable(False, False)

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=10, pady=(8, 0))
        tk.Label(head, text=self.title, bg=BG, fg=ACCENT, font=(FONT, 10, "bold")).pack(side="left")
        st = tk.Label(head, text="준비됨", bg=BG, fg=MUTED, font=(FONT, 9))
        st.pack(side="right")
        dline = tk.Label(root, text="", bg=BG, fg="#e0b060", font=(FONT, 9), anchor="w", justify="left",
                         wraplength=W - 24)
        said = tk.Label(root, text="무엇을 할까요? 아래에 쓰고 Enter.", bg=BG, fg=FG, font=(FONT, 10), anchor="w",
                        justify="left", wraplength=W - 24)
        pline = tk.Label(root, text="", bg=BG, fg="#a8c8a0", font=(FONT, 9), anchor="w", justify="left",
                         wraplength=W - 24)
        pline.pack(fill="x", padx=10, pady=(4, 0))
        dline.pack(fill="x", padx=10, pady=(2, 0))
        said.pack(fill="x", padx=10, pady=(2, 4))
        ent = tk.Entry(root, font=(FONT, 11), bg="#2b3242", fg=FG, insertbackground=FG, relief="flat")
        ent.pack(fill="x", padx=10, pady=(0, 10), ipady=5)
        self._entry = ent

        def send(_e=None):
            text = ent.get().strip()
            if not text:
                return "break"
            ent.delete(0, "end")
            comp["sent_at"] = time.time()
            if typing["job"]:
                root.after_cancel(typing["job"])
                typing["job"] = None
            typing["sent"] = ""
            said.configure(text="나: " + text, fg=MUTED)
            try:
                self.on_send(text)
            finally:
                self.give_back_focus()  # 보내자마자 키보드를 대상 창으로 → 딥다이브 키가 여기로 안 들어옴
            return "break"

        ent.bind("<Return>", send)
        typing = {"job": None, "sent": ""}

        def typed(_e=None):
            # 마지막 키 0.3초 뒤에 지금까지 쓴 글을 보냄 (글자마다 보내지 않음). Enter 는 send 가 처리
            if typing["job"]:
                root.after_cancel(typing["job"])

            def fire():
                typing["job"] = None
                t = ent.get()
                if t != typing["sent"] and self.on_typing:
                    typing["sent"] = t
                    try:
                        self.on_typing(t)
                    except Exception:  # noqa: BLE001
                        pass
            typing["job"] = root.after(300, fire)

        def on_key(e):
            self._last_key = time.time()
            self._has_text = bool(ent.get().strip())
            if e.keysym not in ("Return", "KP_Enter"):
                typed()
        ent.bind("<KeyRelease>", on_key)
        root.bind("<FocusIn>", lambda _e: ent.focus_set())  # 창을 누르면 바로 입력칸에 쓸 수 있게
        comp = {"in": False, "sent_at": 0.0}

        def _cb(fn):
            if fn:
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass

        def focus_in(_e=None):
            if not comp["in"]:
                comp["in"] = True
                _cb(self.on_compose)  # 쓰기 시작 전: 중계기가 지금 화면을 고정해 미리 읽어 둠

        def focus_out(_e=None):
            if comp["in"]:
                comp["in"] = False
                if time.time() - comp["sent_at"] > 1.0:  # Enter 로 보내고 키보드를 돌려준 경우는 '나감' 아님
                    _cb(self.on_blur)

        ent.bind("<FocusIn>", focus_in)
        ent.bind("<FocusOut>", focus_out)
        self._comp = comp
        ent.bind("<Button-1>", lambda _e: ent.focus_force())

        # 멈춤 막대: 포커스를 뺏지 않는 창
        bar = tk.Toplevel(root)
        bar.title(self.title + " 막대")
        bar.overrideredirect(True)
        bar.configure(bg="#11151d")
        bar.attributes("-topmost", True)
        BW, BH = 440, 40
        bar.geometry(f"{BW}x{BH}+{x + (W - BW) // 2}+{y - BH - 8}")

        def btn(txt, cmd, color):
            b = tk.Button(bar, text=txt, command=cmd, font=(FONT, 10, "bold"), bg=color, fg="white", relief="flat",
                          activebackground=color, takefocus=0, padx=8)
            b.pack(side="left", padx=4, pady=5, expand=True, fill="both")
            return b

        def do_pause():
            self.paused = True
            st.configure(text="일시정지됨")
            if self.on_pause:
                self.on_pause()

        def do_resume():
            self.paused = False
            st.configure(text="일하는 중")
            if self.on_resume:
                self.on_resume()

        def do_stop():
            self.paused = False
            st.configure(text="멈춤")
            if self.on_stop:
                self.on_stop()

        def do_handoff_done():
            hb.pack_forget()
            dline.configure(text="계속할게요", fg="#e0b060")
            if self.on_handoff_done:
                self.on_handoff_done()

        hb = tk.Button(bar, text="✅ 다 했어요 (계속)", command=do_handoff_done, font=(FONT, 10, "bold"), bg="#c98a1a",
                       fg="white", relief="flat", activebackground="#c98a1a", takefocus=0, padx=8)
        btn("⏸ 일시정지", do_pause, "#5b6478")
        btn("▶ 계속", do_resume, "#2f7d4f")
        btn("■ 멈춤", do_stop, "#b23b3b")
        bar.withdraw()

        root.update_idletasks()
        bar.update_idletasks()
        self._chat_hwnd = _root_hwnd(root)
        bh = _root_hwnd(bar)
        for h, ex in ((self._chat_hwnd, WS_EX_TOOLWINDOW | WS_EX_TOPMOST),
                      (bh, WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE)):
            u32.SetWindowLongW(h, GWL_EXSTYLE, u32.GetWindowLongW(h, GWL_EXSTYLE) | ex)
            if not (os.environ.get("DEEPDIVE_SHOW_IN_CAPTURE") or os.environ.get("QDIVE_SHOW_IN_CAPTURE")):
                u32.SetWindowDisplayAffinity(h, 0x11)  # 모델이 보는 화면에는 안 찍힘 (채팅창을 눌러 버리지 않게)
        self._hwnds = {self._chat_hwnd, bh}
        self.bar_hwnd = bh
        mypid = os.getpid()

        def tick():
            # 사용자가 마지막으로 쓴 '다른 프로그램' 창 기억 (Enter 뒤 키보드를 돌려줄 곳)
            fg = u32.GetForegroundWindow()
            if fg and fg not in self._hwnds:
                pid = wt.DWORD()
                u32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                if pid.value != mypid:
                    self.last_target = fg
            while True:
                try:
                    kind, v = self._q.get_nowait()
                except queue.Empty:
                    break
                if kind == "say":
                    said.configure(text=v, fg=FG)
                elif kind == "dir":
                    txt, col = v
                    dline.configure(text=txt[-240:], fg=col or "#e0b060")
                elif kind == "plan":
                    pline.configure(text=v)
                elif kind == "handoff":
                    if v:
                        dline.configure(text="✋ 사람 차례: " + v[-200:], fg="#ffcc33")
                        bar.deiconify()
                        hb.pack(side="left", padx=4, pady=5, expand=True, fill="both")
                    else:
                        hb.pack_forget()
                elif kind == "status":
                    st.configure(text=v)
                elif kind == "task":
                    self.running = bool(v)
                    if v:
                        bar.deiconify()
                        st.configure(text="일시정지됨" if self.paused else "일하는 중")
                    else:
                        bar.withdraw()
                        self.paused = False
                        st.configure(text="준비됨")
            if self.is_focused() and self.running and not self.paused:
                st.configure(text="입력 중 - 딥다이브 잠깐 멈춤")
            root.after(120, tick)

        root.after(120, tick)
        self._ready.set()
        root.mainloop()


if __name__ == "__main__":  # 혼자 띄워 보기
    w = ChatWindow(on_send=lambda t: (print("보냄:", t), w.task(True)), on_stop=lambda: (print("멈춤"), w.task(False)))
    while True:
        time.sleep(1)
