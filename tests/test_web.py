"""The web hand on real pages in a real (headless) Chromium."""
import re

import pytest

from deepdive.web_hand import Trouble, pages


def n(w, name):
    m = re.search(rf"^\[(\d+)\] \S+ {re.escape(name)}", w.view(), re.M)
    assert m, f"{name} is not in\n{w.view()}"
    return m[1]


def G(w):
    return w._js("G.join('|')")


def test_page(web, site):
    w = web
    w.do(f"open {site}/office.html")
    v = w.view()
    assert v.startswith("Town office — ") and "field Name (empty)" in v and "(disabled)" in v and "Shadow button" in v and "Inner field" in v and "↓" in v
    # a form in one go
    for x in (f"type {n(w, 'Name')} Kim", f"type {n(w, 'Date')} 2026-12-24", f"pick {n(w, 'Office')} Taxes", f"click {n(w, 'I agree')}", f"type {n(w, 'Notes')} one\\ntwo"):
        w.do(x)
    assert w._js("[nm.value,dt.value,dp.value,ck.checked,memo.value].join('/')") == "Kim/2026-12-24/Taxes/true/one\ntwo"
    a = w.about(n(w, "Submit"))
    assert a["kind"] == "button" and a["name"] == "Submit" and any("Kim" in x for x in a["values"])
    w.do(f"add {n(w, 'Name')} Lee")
    assert w._js("nm.value") == "KimLee"
    w.do(f"type {n(w, 'Name')} Park")
    assert w.about()["submit"] == "Submit"
    w.do("key enter")
    assert "sent Park/Taxes/one\ntwo" in G(w)
    # password fields
    p = n(w, "Password")
    assert w.about(p)["secret"]
    w.do(f"type {p} hunter22")
    assert "hunter22" not in w.view() and "****" in w.view() and "hunter22" not in str(w.about(p)) and "hunter22" not in str(w.about(n(w, "Sign in")))
    with pytest.raises(Trouble):
        w.do(f"take {p} as x")
    # boxes
    w.do(f"click {n(w, 'Clean up')}")
    assert "Delete all notes?" in w.view() and "Delete all notes?" in w.about()["around"]
    with pytest.raises(Trouble):
        w.do("read")
    w.do("ok")
    assert G(w).endswith("deleted")
    w.do(f"click {n(w, 'Notice')}")
    w.told()
    assert w.said == ["Hello"] and G(w).endswith("alert closed")
    # covered, switched off, gone, other programs
    late = n(w, "Files")
    w.do(f"click {n(w, 'Cover')}")
    for x, why in ((f"click {late}", "covered"), (f"click {n(w, 'Not now')}", "switched off"), ("click 9999", "not on the page"), (f"click {n(w, 'Call us')}", "another program"), (f"type {n(w, 'Second page')} x", "not a field")):
        with pytest.raises(Trouble, match=why):
            w.do(x)
    w.do(f"click {n(w, 'Uncover')}")
    w.do(f"click {n(w, 'Files')}")
    w.do(f"click {n(w, 'As PDF')}")
    w.do(f"type {n(w, 'Inner field')} one")
    w.do(f"click {n(w, 'Inner button')}")
    w.do(f"click {n(w, 'Shadow button')}")
    w.do(f"click {n(w, 'Far button')}")
    assert G(w).endswith("pdf|inner one|shadow|bottom")
    w.do(f"file {n(w, 'Attachment')} {__file__}")
    assert G(w).endswith("file test_web.py")
    assert w.about(n(w, "To the bank"))["href"].startswith("https://pay.example-bank.com")
    # a new tab, reading, back again
    assert "new tab" in w.do(f"click {n(w, 'Second page')}")
    assert "12,340,000" in w.do("read october") and "12,340,000" in w.do("take as sum") and "12,340,000" in w.do("read {sum}")
    w.do("tab 1")
    assert w.where()["title"] == "Town office"
    w.do("tab 2")
    assert w.tidy() == 0  # the first tab holds unsent writing and stays
    with pytest.raises(Trouble):
        w.do("open file:///etc/passwd")


def test_picture_and_tap(web, site):
    from io import BytesIO

    from PIL import Image
    w = web
    w.do(f"open {site}/chat.html")
    im = Image.open(BytesIO(w.shot()))
    assert im.format == "JPEG" and max(im.size) <= 1300
    assert max(Image.open(BytesIO(w.shot((0, 0, 500, 500)))).size) <= 1300
    x, y, a, b = w._js("(()=>{const r=c.getBoundingClientRect();return [r.left+200,r.top+90,innerWidth,innerHeight]})()")
    w.do(f"tap {round(x * 1000 / a)} {round(y * 1000 / b)} green box")
    assert "canvas" in G(w)
    w.do(f"type {n(w, 'Message')} hello")
    assert w.about()["submit"] == "Send" and w.about()["multi"]


def test_pages_of_a_long_text():
    t = "intro\n" + "x" * 9000 + "\nArticle 44\nno drinking"
    assert "page 1/2" in pages(t, "law") and "all of it" in pages(t, "law", "2") and "no drinking" in pages(t, "law", "Article 44") and "is not in" in pages(t, "law", "zebra")
    with pytest.raises(Trouble):
        pages(t, "law", "9")
