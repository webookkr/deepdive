"""Leader and hand: a scripted leader, a scripted hand, a real browser."""
import threading

import pytest
from test_loop import User, num

from deepdive import config, llm, prices, safety
from deepdive.duo import HAND, Duo, known, near, steps_of


def duo(fake, web, goal, user=None, **s):
    st = {**config.load(), "lang": "en", **s}
    lead, hand = (llm.Model("other", n, fake.url + "/v1", key="k") for n in ("lead", "deepdive-hand"))
    u = user or User()
    return Duo(goal, st, lead, web, None, prices.Meter(), u, threading.Event(), hand, own=(1,)), u


def test_a_question(fake, web, site):
    fake.answers = [f"open {site}/office.html\ntake the opening hours as page\nwrite when the library is closed from page as answer\nsay answer", "take as page", "The library is closed every Monday."]
    t, u = duo(fake, web, f"when is the library closed, see {site}")
    assert t.run() == {"end": "done", "say": "The library is closed every Monday."}
    assert [b["model"] for b in fake.asked] == ["lead", "deepdive-hand", "lead"] and fake.asked[1]["messages"][0]["content"] == HAND
    kinds = [k for k, _ in u.said]
    assert "plan" in kinds and any(k == "point" and m["who"] == "play" for k, m in u.said)


def test_the_leader_takes_over(fake, web, site):
    fake.answers = [f"open {site}/office.html\nfind the zebra page\nsay done", "none there is no zebra", "say There is no zebra page.\ndone"]
    t, u = duo(fake, web, f"zebra at {site}")
    assert t.run()["say"] == "There is no zebra page."
    assert "This did not work: find the zebra page" in fake.asked[2]["messages"][-1]["content"] and "office.html" in fake.asked[2]["messages"][-1]["content"]


def test_a_no_ends_it(fake, web, site):
    fake.answers = [f"open {site}/office.html\nfind notes\nsay done", lambda b: f"click {num(b, 'Clean up')}", "ok"]
    t, u = duo(fake, web, f"which notes are at {site}", User(allow=False))
    r = t.run()
    assert u.asked and r["say"].startswith("Not allowed") and web._js("G.join()") != "deleted"


def test_the_page_as_the_hand_knows_it():
    p = known("Town — https://a.example/  (shown: 0 to 800 of 2000)\n! Heading: News\n[1] field Search (empty)\n[2] text 900 chars: Hello…\n... 12 more (see <words> narrows the list)")
    assert "(보이는 곳 0~800 / 2000)" in p and "! 쪽 제목: News" in p and "[1] field Search (비어 있음)" in p and "[2] text 900자: " in p and "... 12개 더" in p
    assert known("{a} now holds 12 characters: 'x' … 'x'").startswith("{a} 에 12자를 가져옴: ") and known("✗ line 2 'click 3': [3] cannot be used now (switched off)").startswith("✗ 2번째 줄 'click 3'")


def test_steps():
    assert steps_of("1. open a.example\n- take list as l\nwrite sum from l as s\nput l into body\nsay s") == ["open a.example", "take list as l", "write sum from {l} as s", "put {l} into body", "say {s}"]
    assert "needle word" in near("x" * 9000 + " needle word " + "y" * 9000, "needle word") and len(near("z" * 50000, "q")) < 9000


@pytest.mark.parametrize("goal,kind,want", [("이 글 메일로 보내 줘", "send", True), ("보내지 말고 저장만 해 줘", "send", False), ("날씨 알려 줘", "delete", False), ("책 한 권 주문해 줘", "pay", False), ("draft it, do not send it", "send", False), ("write it and send it", "send", True), ("댓글 올려 줘", "post", True)])
def test_what_was_asked_for(goal, kind, want):
    assert safety.wanted(kind, goal) is want


def test_the_picture():
    from deepdive.scene import LAYERS, Scene
    s = Scene(1280, 800, "en")
    assert s.draw(1.0) == []
    s.recv("start", {}, 1.0)
    s.recv("plan", {"steps": ["open a", "find b"]}, 1.0)
    s.recv("point", {"who": "play", "x": 900, "y": 300, "box": (0, 0, 1280, 760), "text": "press Go", "keys": ["enter"]}, 1.0)
    got = [s.draw(1.0 + i * .05) for i in range(12)]
    assert {x[0] for g in got for x in g} == set(LAYERS) and abs(s.p[0] - 900) < 1 and s.stop
    s.recv("end", {"say": "ready"}, 2.0)
    assert s.draw(3.0) and s.draw(9.0) == []
