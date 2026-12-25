"""python -m deepdive : starts everything on this computer and opens the DeepDive window."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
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


def main() -> int:
    held: dict = {}
    app = overlay = lock = None
    if sys.platform == "win32":
        import ctypes
        lock = single()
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
            overlay = hub.overlay = Overlay(hub.halt, "멈춤" if hub.s["lang"] == "ko" else "Stop")
        except Exception as e:  # noqa: BLE001 without the frame there is still the stop button in the window, and Esc
            print("the frame and stop bar could not be made:", e)
    srv = serve(hub)
    url = f"http://127.0.0.1:{hub.port}/#{hub.token}"
    if os.environ.get("DEEPDIVE_PRINT_URL"):
        print(url, flush=True)
    else:
        window(url)
        print("딥다이브가 켜졌습니다. 이 창을 닫으면 끝납니다. / DeepDive is running. Closing this window ends it.", flush=True)
    try:
        if overlay:
            overlay.run()
        else:
            threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        hub.halt()
        srv.shutdown()
        if hub.web.page:
            hub.web.quit()
        del app, lock
    return 0


if __name__ == "__main__":
    sys.exit(main())
