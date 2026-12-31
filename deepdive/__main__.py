"""python -m deepdive                 starts everything on this computer and opens the DeepDive window
python -m deepdive --way hand      sets the way of working: hand (Muse + 2B), deep (two DeepSeeks), one (one model)
python -m deepdive --accept        you have read what the first window says (README, "안전" / "Safety")
python -m deepdive --check         are the models there, do they answer (exit code 0 = yes)
python -m deepdive --do "..."      does one request, prints each step and the answer, and ends (exit code 0 = done)"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import webbrowser

from . import config
from .server import Hub, serve
from .web_hand import Trouble, Web, browser


def window(url: str) -> None:
    """The control page as a small window of its own, apart from the browser the agent works in."""
    if sys.platform == "win32":
        try:
            subprocess.Popen([browser(), f"--app={url}", f"--user-data-dir={config.HOME / 'window'}", "--no-first-run", "--no-default-browser-check", "--window-size=520,820"])
            return
        except (OSError, Trouble):
            pass
    webbrowser.open(url)


def single():
    """One DeepDive at a time: two would fight over the mouse."""
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k.CreateMutexW(None, False, "Local\\DeepDive-single")
    return h if ctypes.get_last_error() != 183 else None


def check() -> int:
    r = Hub().test()
    print("ok" if r["ok"] else "not ok: " + (r.get("error") or r.get("code") or "?"), {k: r[k] for k in ("seconds", "sees") if k in r}, flush=True)
    return 0 if r["ok"] else 1


def one(hub, goal: str, box: dict) -> None:
    """One request from the command line. Without a person at the keyboard every question is answered with no."""
    last, person = hub.n, bool(sys.stdin and sys.stdin.isatty())
    why = hub.begin(goal)
    if why:
        print("could not start:", {"notice": "read the Safety part of the README first, then: python -m deepdive --accept"}.get(why, why), flush=True)
        return
    while True:
        for e in hub.since(last):
            last, k = e["n"], e["kind"]
            if k in ("word", "role", "act", "blocked"):
                print({"act": "  ", "blocked": "  blocked: "}.get(k, "# ") + str(e.get("text") or e.get("line")), flush=True)
            elif k == "question":
                ask = e.get("q") == "ask"
                print("? " + str(e.get("text") or e.get("what") or e.get("why")) + " " + str(e.get("line") or ""), flush=True)
                a = input("> ") if person else ""
                hub.answers.put((e["id"], (a or "Nobody can answer now; go on without it, or say what is missing.") if ask else a.strip().lower() in ("y", "yes", "예", "네")))
            elif k == "end":
                print(f"\n{e.get('say') or ''}\n[{e['end']}, {e['seconds']} s, {e['cost']['calls']} questions, {e['cost']['input']}+{e['cost']['output']} tokens]", flush=True)
                box["code"] = 0 if e["end"] == "done" else 2
                return


def main() -> int:
    for a in (sys.stdout, sys.stderr):
        if hasattr(a, "reconfigure"):
            a.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if args[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if args[:1] == ["--way"]:
        if args[1:2] and args[1] in config.WAYS:
            s = config.load()
            config.merge(s, config.WAYS[args[1]])
            config.save(s)
            print("way:", args[1])
            return 0
        print("--way " + " | ".join(config.WAYS))
        return 1
    if args == ["--accept"]:
        s = config.load()
        s["accepted"] = True
        config.save(s)
        return 0
    if args == ["--check"]:
        return check()
    goal, box = " ".join(args[1:]).strip() if args[:1] == ["--do"] else "", {"code": 1}
    if args and not goal:
        print(__doc__)
        return 1
    held: dict = {}
    app = overlay = lock = None
    if sys.platform == "win32":
        import ctypes
        lock = single()
        if not lock and goal:
            print("DeepDive is already running: close it first")
            return 1
        if not lock:
            ctypes.windll.user32.MessageBoxW(None, "딥다이브가 이미 켜져 있습니다.\nDeepDive is already running.", "DeepDive", 0x40)
            return 1
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    hub = Hub()
    hub.web = Web(stop=hub.stop.is_set, held=held)
    if sys.platform == "win32":
        from .win import drive, watch
        from .win.app_hand import App, show_control
        app = hub.app = App(stop=hub.stop.is_set, held=held)
        hub.front = show_control
        w = watch.Watch(hub.halt)
        drive.stop, drive.idle = hub.stop.is_set, w.idle
        try:
            from .win.overlay import Overlay
            overlay = hub.overlay = Overlay(hub.halt, hub.s["lang"])
        except Exception as e:  # noqa: BLE001 without the frame there is still the stop button in the window, and Esc
            print("the frame and stop bar could not be made:", e)
    srv = serve(hub)
    url = f"http://127.0.0.1:{hub.port}/#{hub.token}"
    if goal:
        def work():
            one(hub, goal, box)
            time.sleep(2 if overlay else 0)
            overlay.close() if overlay else box["over"].set()
        box["over"] = threading.Event()
        threading.Thread(target=work, daemon=True).start()
    elif os.environ.get("DEEPDIVE_PRINT_URL"):
        print(url, flush=True)
    else:
        window(url)
        print("딥다이브가 켜졌습니다. 이 창을 닫으면 끝납니다. / DeepDive is running. Closing this window ends it.", flush=True)
    try:
        if overlay:
            overlay.run()
        else:
            box.get("over", threading.Event()).wait()
    except KeyboardInterrupt:
        pass
    finally:
        hub.halt()
        srv.shutdown()
        if hub.web.page:
            hub.web.quit()
        del app, lock
    return box["code"] if goal else 0


if __name__ == "__main__":
    sys.exit(main())
