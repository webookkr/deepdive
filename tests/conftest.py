"""A stand-in for the model service (no real API is ever called) and a local web site."""
import functools
import glob
import http.server
import json
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DEEPDIVE_HOME", "/nonexistent-deepdive-tests")
PAGES = Path(__file__).parent / "pages"


def pytest_configure(config):
    for k in list(os.environ):  # keys of the person who runs the tests must never be used
        if k.startswith("DEEPDIVE_KEY_") or k.endswith("_API_KEY"):
            os.environ.pop(k)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    from deepdive import config, keys
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(keys, "_mem", {})
    return tmp_path / "home"


class Fake:
    """answers: texts, or callables (request body) -> text, or (status, body) for an error."""

    def __init__(self):
        self.asked, self.heads, self.paths, self.answers, self.usage = [], [], [], [], {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200}
        self.models, self.slow = ["test-model"], 0
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, d):
                b = json.dumps(d).encode()
                self.send_response(code)
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                me.heads.append(dict(self.headers))
                self._json(200, {"data": [{"id": m} for m in me.models]})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["content-length"]))
                me.paths.append(self.path)
                me.heads.append({k.lower(): v for k, v in self.headers.items()})
                if "json" not in self.headers.get("content-type", ""):
                    me.asked.append(raw)
                    return self._json(200, {"text": "hello there"})
                b = json.loads(raw)
                me.asked.append(b)
                a = me.answers.pop(0) if me.answers else "say nothing left\ndone"
                a = a(b) if callable(a) else a
                if isinstance(a, tuple):
                    return self._json(*a)
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                import time
                time.sleep(me.slow)
                try:
                    if self.path.endswith("/messages"):
                        ev = [{"type": "message_start", "message": {"usage": {"input_tokens": 100, "cache_read_input_tokens": 700, "cache_creation_input_tokens": 200}}}, {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hm"}}]
                        ev += [{"type": "content_block_delta", "delta": {"type": "text_delta", "text": x}} for x in (a[:5], a[5:])] + [{"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 50}}]
                    else:
                        ev = [{"choices": [{"delta": {"reasoning_content": "hm"}}]}] + [{"choices": [{"delta": {"content": x}, "finish_reason": None}]} for x in (a[:5], a[5:])] + [{"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": me.usage}]
                    for e in ev:
                        self.wfile.write(b"data: " + json.dumps(e).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    pass
                return None
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"


@pytest.fixture
def fake():
    f = Fake()
    yield f
    f.srv.shutdown()


@pytest.fixture(scope="session")
def site():
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(PAGES)))
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def chromium():
    for p in (os.environ.get("DEEPDIVE_TEST_BROWSER", ""), *glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome")), "/usr/bin/chromium", "/usr/bin/google-chrome"):
        if p and os.path.exists(p):
            return p
    return ""


@pytest.fixture
def web(tmp_path):
    from deepdive.web_hand import Web
    if not chromium():
        pytest.skip("no Chromium (set DEEPDIVE_TEST_BROWSER)")
    w = Web(tmp_path / "browser", chromium(), ("--headless", "--no-sandbox", "--password-store=basic"))
    yield w
    w.quit()
