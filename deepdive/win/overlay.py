"""What the user sees while DeepDive works: a coloured frame around the screen and a small bar with a stop button."""
from __future__ import annotations

import ctypes
import queue

COLOUR, PAPER, INK = "#e0457b", "#1d2430", "#ffffff"


class Overlay:
    def __init__(self, on_stop, label: str = "Stop"):
        import tkinter as tk
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        self.on = False
        w, h, t = self.root.winfo_screenwidth(), self.root.winfo_screenheight(), 4
        self.edges = []
        for x, y, a, b in ((0, 0, w, t), (0, h - t, w, t), (0, 0, t, h), (w - t, 0, t, h)):
            e = tk.Toplevel(self.root, bg=COLOUR)
            e.overrideredirect(True)
            e.geometry(f"{a}x{b}+{x}+{y}")
            e.attributes("-topmost", True)
            self.edges.append(e)
        self.bar = tk.Toplevel(self.root, bg=PAPER)
        self.bar.overrideredirect(True)
        self.bar.attributes("-topmost", True)
        tk.Label(self.bar, text="●", fg=COLOUR, bg=PAPER, font=("Malgun Gothic", 11)).pack(side="left", padx=(12, 4), pady=6)
        self.text = tk.Label(self.bar, text="DeepDive", fg=INK, bg=PAPER, font=("Malgun Gothic", 10), anchor="w", width=46)
        self.text.pack(side="left")
        self.button = tk.Button(self.bar, text=label, command=on_stop, bg=COLOUR, fg=INK, activebackground="#ff5f94", activeforeground=INK, relief="flat", font=("Malgun Gothic", 10, "bold"), padx=14)
        self.button.pack(side="left", padx=10, pady=6)
        self.root.update_idletasks()
        self.bar.geometry(f"+{max(0, (w - self.bar.winfo_reqwidth()) // 2)}+6")
        self.windows = [*self.edges, self.bar]
        self._style()
        for x in self.windows:
            x.withdraw()
        self.root.after(100, self._tick)

    def _style(self) -> None:
        """The frame lets presses through; the bar never takes the keyboard away from the program being worked."""
        try:
            u = ctypes.windll.user32
        except AttributeError:
            return
        for x in self.windows:
            h = u.GetParent(x.winfo_id()) or x.winfo_id()
            u.SetWindowLongW(h, -20, u.GetWindowLongW(h, -20) | 0x08000000 | 0x80 | (0x20 | 0x80000 if x is not self.bar else 0))
            if x is not self.bar:
                x.attributes("-alpha", 0.75)

    def show(self, on: bool, text: str = "", label: str = "") -> None:
        """From any thread."""
        self.q.put((on, text, label))

    def close(self) -> None:
        self.q.put(None)

    def _tick(self) -> None:
        try:
            while True:
                m = self.q.get_nowait()
                if m is None:
                    self.root.destroy()
                    return
                on, text, label = m
                if text:
                    self.text.config(text="DeepDive · " + " ".join(text.split())[:60])
                if label:
                    self.button.config(text=label)
                if on != self.on:
                    self.on = on
                    for x in self.windows:
                        x.deiconify() if on else x.withdraw()
        except queue.Empty:
            pass
        self.root.after(100, self._tick)

    def run(self) -> None:
        self.root.mainloop()
