"""Windows UI Automation, always from one thread of its own: elements made in one thread and used in another crash the program."""
from __future__ import annotations

import queue
import threading
import time

_jobs: queue.Queue = queue.Queue()
_lock = threading.Lock()
_thread = None


def _worker():
    import uiautomation as auto
    auto.UIAutomationInitializerInThread().__enter__()  # stays until the program ends
    while True:
        fn, args, done = _jobs.get()
        try:
            done.append(fn(auto, *args))
        except Exception as e:  # noqa: BLE001
            done.append(e)


def run(fn, *args, wait: float = 10):
    """fn(auto, *args) in that thread. None: it failed or took too long."""
    global _thread
    with _lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_worker, daemon=True)
            _thread.start()
    done: list = []
    _jobs.put((fn, args, done))
    end = time.time() + wait
    while not done and time.time() < end:
        time.sleep(0.01)
    return None if not done or isinstance(done[0], Exception) else done[0]
