"""The control page and the work behind it, in one program. Listens on 127.0.0.1 only; every call needs the key made at this start."""
from __future__ import annotations

import json
import queue
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, config, keys, llm, prices, safety, voice
from .duo import HAND, HELLO, NAME, Duo
from .loop import Task

PAGE = Path(__file__).parent / "ui" / "index.html"


class Screen:
    """What the loop calls to talk to the user."""

    def __init__(self, hub: "Hub"):
        self.hub = hub

    def tell(self, kind: str, **m) -> None:
        self.hub.push(kind, **m)

    def _wait(self, kind: str, **m):
        h = self.hub
        while not h.answers.empty():
            h.answers.get_nowait()
        n = secrets.token_hex(4)
        h.open = {"id": n, "kind": kind, **m}
        if h.front:
            try:
                h.front()
            except Exception:  # noqa: BLE001 the bar at the top of the screen says it too
                pass
        h.push("question", **{("q" if k == "kind" else k): v for k, v in h.open.items()})
        try:
            while not h.stop.is_set():
                try:
                    i, a = h.answers.get(timeout=0.2)
                    if i == n:
                        return a
                except queue.Empty:
                    pass
            return None
        finally:
            h.open = None
            h.push("closed", id=n)

    def ask(self, question: str) -> str:
        return str(self._wait("ask", text=question) or "")

    def allow(self, shown: dict) -> bool:
        return self._wait("allow", **shown) is True

    def more(self, why: str) -> bool:
        return self._wait("more", why=why) is True


class Hub:
    def __init__(self, web=None, app=None, overlay=None):
        self.s = config.load()
        self.token, self.port = secrets.token_urlsafe(24), 0
        self.events: list = []
        self.n = 0
        self.cond = threading.Condition()
        self.stop, self.answers, self.open = threading.Event(), queue.Queue(), None
        self.busy, self.thread = False, None
        self.web, self.app, self.overlay = web, app, overlay
        self.start_lock = threading.Lock()
        self.front = None  # brings the control page to the front when the user has to answer

    # ---- events for the page
    def push(self, kind: str, **m) -> None:
        with self.cond:
            self.n += 1
            self.events = (self.events + [{"n": self.n, "t": round(time.time(), 1), "kind": kind, **m}])[-1000:]
            self.cond.notify_all()
        if self.overlay:
            self.overlay.event(kind, m)
        if self.s["log"] and kind not in ("think", "cost", "point"):
            try:
                d = config.HOME / "logs"
                d.mkdir(parents=True, exist_ok=True)
                with open(d / time.strftime("%Y-%m-%d.log"), "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "kind": kind, **m}, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def since(self, n: int, wait: float = 20) -> list:
        with self.cond:
            if self.n <= n:
                self.cond.wait(wait)
            return [e for e in self.events if e["n"] > n]

    # ---- settings
    def state(self) -> dict:
        s = self.s
        p = prices.of(s["provider"], s["model"], s["prices"])
        return {"version": __version__, "settings": s, "providers": {k: {**{a: v[a] for a in ("name", "models", "url", "key", "key_page")}, "has_key": bool(keys.get(k))} for k, v in config.PROVIDERS.items()},
                "voice_key": bool(keys.get("voice")), "busy": self.busy, "question": self.open, "windows": sys.platform == "win32", "sees": config.sees(s), "price": p, "price_checked": prices.CHECKED, "n": self.n,
                "blocked": len(safety.MONEY)}

    def model(self, who: str = "main") -> llm.Model:
        s = self.s
        if who == "player":
            p = s["player"]
            m = llm.Model(p["provider"], p["model"], p["url"], "off", config.sees(s, p["provider"], p["model"] or "-"))
            if m.model.startswith(NAME):
                m.extra = {"temperature": 0, "chat_template_kwargs": {"enable_thinking": False}}
            return m
        return llm.Model(s["provider"], s["model"], s["url"], s["effort"], config.sees(s))

    # ---- work
    def begin(self, goal: str) -> str:
        """'' when it started, else the reason."""
        goal = goal.strip()
        with self.start_lock:
            if not goal:
                return "empty"
            if not self.s["accepted"]:
                return "notice"
            if self.busy:
                return "busy"
            try:
                m = self.model()
                player = self.model("player") if self.s["player"]["on"] else None
            except llm.ModelError as e:
                return e.code
            self.busy = True
            self.stop.clear()
        self.push("start", text=safety.mask(goal, safety.secrets_in(goal)))
        self.thread = threading.Thread(target=self._work, args=(goal, m, player), daemon=True)
        self.thread.start()
        return ""

    def _work(self, goal: str, m, player) -> None:
        t, meter, r = time.time(), prices.Meter(self.s["prices"]), {"end": "error", "say": ""}
        try:
            if self.web is not None:
                self.web.keep.clear()
            r = (Duo if player else Task)(goal, dict(self.s), m, self.web, self.app, meter, Screen(self), self.stop, player, own=(self.port,), tip_folder=config.HOME / "tips").run()
        except Exception as e:  # noqa: BLE001 the page must always hear that it ended
            r = {"end": "error", "say": f"{type(e).__name__}: {e}", "code": "bug"}
        finally:
            try:
                if self.web is not None and self.web.page:
                    self.web.tidy()
            except Exception:  # noqa: BLE001
                pass
            self.busy = False
            secret = safety.secrets_in(goal)
            self.push("end", seconds=round(time.time() - t, 1), cost=meter.view(), **{k: safety.mask(v, secret) if isinstance(v, str) else v for k, v in r.items()})

    def halt(self) -> None:
        if self.busy:
            self.stop.set()
            self.push("stopping")

    def test(self) -> dict:
        try:
            m = self.model()
            r = llm.check(m)
            if r["ok"] and self.s["player"]["on"]:
                a, u = self.model("player").ask(HAND, [{"role": "user", "content": HELLO}], 400)
                r["used"].append(u)
                if "click 7" not in a:
                    r.update(ok=False, error=f"the player answered: {a[:120]}", code="player")
        except llm.ModelError as e:
            return {"ok": False, "error": str(e), "code": e.code}
        meter = prices.Meter(self.s["prices"])
        for u in r.pop("used"):
            meter.add(m.provider, m.model, u)
        if r["ok"]:
            self.s["sees"] = r["sees"]
            config.save(self.s)
        return {**r, "cost": meter.view()}

    def call(self, name: str, b: dict):
        """The calls of the page."""
        if name == "state":
            return self.state()
        if name == "settings":
            new = b.get("settings") or {}
            other = (new.get("provider", self.s["provider"]), new.get("model", self.s["model"]), new.get("url", self.s["url"])) != (self.s["provider"], self.s["model"], self.s["url"])
            config.merge(self.s, new)
            if other and "sees" not in new:
                self.s["sees"] = None
            config.save(self.s)
            return self.state()
        if name == "key":
            who = b.get("provider")
            if who not in config.PROVIDERS and who != "voice":
                return {"error": "provider"}
            try:
                keys.put(who, str(b.get("key") or ""))
            except (ValueError, OSError) as e:
                return {"error": str(e)}
            return self.state()
        if name == "models":
            try:
                return {"models": self.model_list(b.get("provider") or self.s["provider"], b.get("url") or "")}
            except llm.ModelError as e:
                return {"error": str(e), "code": e.code}
        if name == "test":
            return self.test()
        if name == "run":
            return {"error": self.begin(str(b.get("goal") or "")[:20000])}
        if name == "stop":
            self.halt()
            return {}
        if name == "answer":
            self.answers.put((b.get("id"), b.get("answer")))
            return {}
        if name == "browser":  # so that the user can sign in to sites beforehand
            if self.busy:
                return {"error": "busy"}
            try:
                self.web.start()
                return {}
            except Exception as e:  # noqa: BLE001
                return {"error": str(e)}
        return None

    def model_list(self, provider: str, url: str) -> list:
        if provider not in config.PROVIDERS:
            raise llm.ModelError("unknown provider", "address")
        return llm.Model(provider, "-", url, key=None).models()


def handler(hub: Hub):
    class H(BaseHTTPRequestHandler):
        server_version = "DeepDive"
        sys_version = ""

        def log_message(self, *a):
            pass

        def _send(self, code: int, data: bytes, kind: str = "application/json; charset=utf-8"):
            self.send_response(code)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.send_header("cache-control", "no-store")
            self.send_header("x-content-type-options", "nosniff")
            self.send_header("x-frame-options", "DENY")
            self.send_header("referrer-policy", "no-referrer")
            self.send_header("content-security-policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            try:
                self.end_headers()
                self.wfile.write(data)
            except OSError:  # the window was closed meanwhile
                pass

        def _mine(self) -> bool:
            """Only this computer's own page: other sites in a browser must not be able to call this."""
            ours = {f"127.0.0.1:{hub.port}", f"localhost:{hub.port}"}
            if self.headers.get("host") not in ours:
                return False
            o = self.headers.get("origin")
            return not o or o in {"http://" + x for x in ours}

        def _key(self) -> bool:
            return secrets.compare_digest((self.headers.get("x-deepdive") or "").encode("utf-8", "replace"), hub.token.encode())

        def do_GET(self):
            if not self._mine():
                return self._send(403, b"{}")
            if self.path.split("?")[0] == "/":
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            return self._send(404, b"{}")

        def do_POST(self):
            if not self._mine() or not self._key():
                return self._send(403, b"{}")
            try:
                n = int(self.headers.get("content-length") or 0)
            except ValueError:
                return self._send(400, b"{}")
            if not 0 <= n <= 9 * 1024 * 1024:
                return self._send(413, b"{}")
            raw, name = self.rfile.read(n), self.path.strip("/")
            if name == "voice":
                try:
                    out = {"text": voice.transcribe(raw, hub.s)} if hub.s["voice"] == "api" else {"error": "off"}
                except llm.ModelError as e:
                    out = {"error": str(e), "code": e.code}
                return self._send(200, json.dumps(out, ensure_ascii=False).encode())
            try:
                b = json.loads(raw or b"{}")
                assert isinstance(b, dict)
            except (ValueError, AssertionError):
                return self._send(400, b"{}")
            try:
                out = {"events": hub.since(int(b.get("n") or 0))} if name == "events" else hub.call(name, b)
            except Exception as e:  # noqa: BLE001
                out = {"error": f"{type(e).__name__}: {e}"}
            return self._send(404 if out is None else 200, json.dumps(out if out is not None else {}, ensure_ascii=False).encode())
    return H


def serve(hub: Hub) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(hub))
    srv.daemon_threads = True
    hub.port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
