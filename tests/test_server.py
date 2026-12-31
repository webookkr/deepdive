"""The control page: who may call it, a whole request through it, and the page itself in a browser."""
import json
import time
import urllib.error
import urllib.request

import pytest

from conftest import chromium
from deepdive import config, keys
from deepdive.server import Hub, serve


@pytest.fixture
def hub(web):
    h = Hub(web)
    web.stop = h.stop.is_set
    s = serve(h)
    yield h
    h.halt()
    s.shutdown()


def call(h, name, b=None, **head):
    r = urllib.request.Request(f"http://127.0.0.1:{h.port}/{name}", json.dumps(b or {}).encode(), {"x-deepdive": h.token, **head}, method="POST")
    return json.load(urllib.request.urlopen(r, timeout=30))


def test_only_the_own_page_may_call(hub):
    for head in ({"x-deepdive": "wrong"}, {"x-deepdive": hub.token, "origin": "https://evil.example"}, {"x-deepdive": hub.token, "host": "evil.example"}):
        with pytest.raises(urllib.error.HTTPError) as e:
            call(hub, "state", None, **head)
        assert e.value.code == 403
    assert call(hub, "state")["providers"]["deepseek"]["has_key"] is False


def test_key_is_never_shown_again(hub, home):
    st = call(hub, "key", {"provider": "deepseek", "key": "sk-secret-1"})
    assert st["providers"]["deepseek"]["has_key"] and "sk-secret-1" not in json.dumps(st) + (home / "settings.json").read_text() if (home / "settings.json").exists() else "sk-secret-1" not in json.dumps(st)
    assert keys.get("deepseek") == "sk-secret-1" and call(hub, "key", {"provider": "nope", "key": "x"})["error"]


def test_notice_and_key_come_first(hub):
    assert call(hub, "run", {"goal": "x"})["error"] == "notice"
    call(hub, "settings", {"settings": {"accepted": True}})
    assert call(hub, "run", {"goal": "x"})["error"] == "key" and call(hub, "run", {"goal": " "})["error"] == "empty"


def wait(h, kind, n=0):
    end = time.time() + 40
    while time.time() < end:
        for e in h.since(n, 1):
            if e["kind"] == kind:
                return e
    raise AssertionError(f"no {kind}: {h.events[-5:]}")


def test_a_request_with_a_question(hub, fake, site, home):
    call(hub, "settings", {"settings": {"accepted": True, "provider": "local", "url": fake.url, "model": "m", "lang": "en", "player": {"on": False}}})
    fake.answers = [f"open {site}/office.html", lambda b: "click " + __import__("re").search(r"\[(\d+)\] button Clean up", b["messages"][-1]["content"])[1], "ok", "say Deleted.\ndone"]
    assert call(hub, "run", {"goal": f"look at the notes at {site}"})["error"] == "" and call(hub, "run", {"goal": "y"})["error"] == "busy"
    q = wait(hub, "question")
    assert q["q"] == "allow" and q["rule"] == "delete" and call(hub, "state")["question"]["id"] == q["id"]
    call(hub, "answer", {"id": "other", "answer": True})
    call(hub, "answer", {"id": q["id"], "answer": True})
    e = wait(hub, "end")
    assert e["end"] == "done" and e["say"] == "Deleted." and e["cost"]["usd"] == 0 and not hub.busy and not (home / "logs").exists()


def test_stop_during_a_question(hub, fake):
    call(hub, "settings", {"settings": {"accepted": True, "provider": "local", "url": fake.url, "log": True, "player": {"on": False}}})
    fake.answers = ["ask What is your name?"]
    call(hub, "run", {"goal": "x with password hunter22"})
    wait(hub, "question")
    call(hub, "stop")
    assert wait(hub, "end")["end"] == "stopped"
    log = next((config.HOME / "logs").glob("*.log")).read_text()
    assert "hunter22" not in log and "****" in log


def test_connection_test_and_names(hub, fake):
    call(hub, "settings", {"settings": {"provider": "local", "url": fake.url, "model": "x", "player": {"provider": "local", "url": fake.url, "model": "deepdive-hand"}}})
    fake.answers = ["ready", "red green", "click 7"]
    r = call(hub, "test")
    assert r["ok"] and r["sees"] and call(hub, "state")["sees"] is True and call(hub, "models", {"provider": "local", "url": fake.url})["models"] == ["test-model"]


def test_the_page(hub, fake, site):
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chromium(), args=["--no-sandbox"])
        bad = []

        def page(**k):
            g = b.new_page(viewport={"width": 520, "height": 820}, **k)
            g.on("pageerror", lambda e: bad.append(str(e)))
            g.on("console", lambda m: bad.append(m.text) if m.type == "error" else None)
            return g
        g = page()  # with its own content rules, as the user gets it
        g.goto(f"http://127.0.0.1:{hub.port}/#{hub.token}")
        g.wait_for_selector("#ny")
        g.close()
        pg = page(bypass_csp=True)  # Playwright's waiting needs eval, which the page forbids
        pg.goto(f"http://127.0.0.1:{hub.port}/#{hub.token}")
        pg.wait_for_function("document.getElementById('notice').textContent.includes('시작하기 전에')")
        pg.click("#nl")
        pg.wait_for_function("document.getElementById('notice').textContent.includes('Before you start')")
        pg.click("#ny")
        pg.wait_for_selector("#sheet.on")
        pg.fill("#fk", "sk-secret-2")
        pg.click("#bs")
        pg.wait_for_selector("#sheet.on", state="hidden")
        assert keys.get("deepseek") == "sk-secret-2"
        pg.click("#bset")
        pg.select_option("#fp", "local")
        pg.fill("#fu", fake.url)
        fake.answers = ["ready", "red and green"]
        pg.click("#bl")
        pg.wait_for_function("document.getElementById('fm').value==='test-model'")
        pg.click("#bt")
        pg.wait_for_function("document.getElementById('tr').textContent.includes('sees pictures')")
        pg.click("#bs")
        fake.answers = [f"# Opening\nopen {site}/office.html", "ask Which <b>one</b>?", "say The answer is <i>two</i>.\ndone"]
        pg.fill("#goal", f"look at {site}")
        pg.press("#goal", "Enter")
        pg.wait_for_selector(".card input", timeout=30000)
        assert pg.inner_text(".card h3") == "Which <b>one</b>?"
        pg.fill(".card input", "two")
        pg.press(".card input", "Enter")
        pg.wait_for_selector(".sum", timeout=30000)
        assert "The answer is <i>two</i>." in pg.inner_text("#log") and "3 questions" in pg.inner_text(".sum") and pg.is_disabled("#bstop")
        assert pg.evaluate("document.documentElement.scrollWidth<=innerWidth")
        pg.reload()
        pg.wait_for_function("document.getElementById('brun').textContent==='Go'")
        if d := __import__("os").environ.get("DEEPDIVE_SHOTS"):
            pg.evaluate("on({n:99,kind:'question',q:'allow',id:'z',rule:'send',line:'click [Send]',place:'Talk',url:'https://a.example/',what:'Send',values:['Message: hello']})")
            pg.screenshot(path=d + "/page.png")
            pg.click("#bset")
            pg.screenshot(path=d + "/settings.png")
        assert not bad, bad
        b.close()
