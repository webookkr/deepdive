"""The Windows side with stand-ins for Windows. This checks the logic only: nothing here shows that it works on a real Windows PC."""
import ctypes
import os
import sys
import time
from unittest import mock

import pytest

if sys.platform == "win32":
    pytest.skip("stand-ins are for other systems", allow_module_level=True)

if not hasattr(ctypes, "WINFUNCTYPE"):
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    ctypes.windll = mock.MagicMock()
    ctypes.WinDLL = mock.MagicMock()

from deepdive.web_hand import Trouble  # noqa: E402
from deepdive.win import app_hand as a  # noqa: E402
from deepdive.win import drive, launch, watch  # noqa: E402


@pytest.fixture
def app(monkeypatch):
    """A notepad with a menu and a save window that really writes a file."""
    w = a.App()
    st = {"title": {1: "Untitled - Notepad", 2: "Save As"}, "cls": {1: "Notepad", 2: "#32770"}, "open": [1], "typed": [], "keys": [], "name": ""}
    monkeypatch.setattr(a, "title", lambda h: st["title"].get(h, ""))
    monkeypatch.setattr(a, "cls", lambda h: st["cls"].get(h, ""))
    monkeypatch.setattr(a, "pid", lambda h: 77)
    monkeypatch.setattr(a, "process", lambda h: "notepad.exe")
    monkeypatch.setattr(a, "windows", lambda: list(reversed(st["open"])))
    monkeypatch.setattr(a, "u32", mock.MagicMock())
    monkeypatch.setattr(a.App, "_pictext", lambda self: [])

    def scan(self, auto, tops):
        out = []
        self.texts = {}
        for h in tops:
            rows = [(10, 50030, "text area", "Text editor", "", 400), (11, 50011, "menu", "File", "", 20)] if h == 1 else [(20, 50004, "field", "File name:", st["name"], 20), (21, 50003, "list", "Save as type:", "Text (*.txt)", 20), (22, 50000, "button", "Save", "", 20)]
            for n, t, k, nm, v, hh in rows:
                self.el[n] = {"e": object(), "h": h, "t": t, "n": nm, "k": k, "r": (0, 0, 100, hh)}
                out.append({"id": n, "k": k, "n": nm, "v": v, "st": [], "off": False, "key": "", "h": h})
            self.texts[h] = []
        return out

    def value(self, auto, n, text):
        if n == 20 and text is None:
            return True, st["name"]
        return (True, "Text (*.txt)") if n == 21 else (False, None)

    def key(c):
        st["keys"].append(c)
        if c == "ctrl+shift+s":
            st["open"] = [1, 2]
        return True

    def typed(t):
        st["typed"].append(t)
        if 2 in st["open"]:
            st["name"] = t

    def press(self, n, how=""):
        if n == 22:
            with open(st["disk"](st["name"]), "w") as f:
                f.write("hello")
            st["open"] = [1]
    monkeypatch.setattr(a.App, "_scan", scan)
    monkeypatch.setattr(a.App, "_value", value)
    monkeypatch.setattr(a.App, "_real_click", press)
    monkeypatch.setattr(a.App, "_press", lambda self, auto, n, how: "real")
    monkeypatch.setattr(a.uia, "run", lambda fn, *x, wait=0: fn(None, *x))
    monkeypatch.setattr(drive, "sure", lambda h: None)
    monkeypatch.setattr(drive, "key", key)
    monkeypatch.setattr(drive, "type_text", typed)
    w.top, w.st = 1, st
    return w


def test_list_and_safety_facts(app):
    v = app.view()
    assert "■ Untitled - Notepad" in v and "[10] text area Text editor" in v and app.where() == {"hand": "app", "title": "Untitled - Notepad", "process": "notepad.exe", "mine": False}
    app.st["open"] = [1, 2]
    v = app.view()
    assert v.index("▲ in front of it: Save As") < v.index("■ Untitled") and "Save As" in app.about("22")["around"]


def test_save_from_start_to_end(app, tmp_path, monkeypatch):
    disk = lambda p: str(tmp_path / p.rsplit("\\", 1)[-1])  # noqa: E731
    app.st["disk"] = disk
    real_file, real_dir = os.path.isfile, os.path.isdir
    monkeypatch.setattr(os.path, "isdir", lambda p: True if str(p).startswith("D:") else real_dir(p))
    monkeypatch.setattr(os.path, "exists", lambda p: real_file(disk(p)))
    monkeypatch.setattr(os.path, "isfile", lambda p: real_file(disk(p)) if str(p).startswith("D:") else real_file(p))
    monkeypatch.setattr(os.path, "dirname", lambda p: "D:\\x")
    monkeypatch.setattr(a.files, "report", lambda p, s=0: "SAVED: " + p if real_file(disk(p)) else "MISSING")
    monkeypatch.setattr(a.files, "saved", lambda p, s=0: "SAVED: " + p if real_file(disk(p)) else "MISSING")
    app.fresh(r"write hello and save as D:\x\note.txt")
    assert app.do(r"save D:\x\note.txt") == r"SAVED: D:\x\note.txt" and "ctrl+shift+s" in app.st["keys"] and app.st["typed"][-1] == r"D:\x\note.txt"
    with pytest.raises(Trouble, match="already a file"):
        app.do(r"save D:\x\note.txt")


def test_wrong_name_is_not_saved(app):
    app.fresh(r"write hello and save as D:\x\note.txt")
    app.st["open"], app.st["name"] = [1, 2], "Untitled.txt"
    app.view()
    with pytest.raises(Trouble, match="not the one asked for"):
        app.do("click 22")
    with pytest.raises(Trouble, match="not the one asked for"):
        app.do("key enter")
    with pytest.raises(Trouble, match="script"):
        app.do(r"type 20 D:\x\a.bat")


def test_command_windows_and_carried_text(app):
    app.keep["notes"] = "line one"
    app.do('type "{notes}"')
    assert app.st["typed"] == ["line one"] and "line one" in app.do("read {notes}")
    with pytest.raises(Trouble):
        app.do("type 5 {missing}")
    app.st["cls"][1] = "ConsoleWindowClass"
    for x in ("type hello", "key enter", "add 3 dir"):
        with pytest.raises(Trouble, match="command window"):
            app.do(x)


def test_names_from_pictures():
    for got, want in ((["0 『후 외벽:1"], "외벽:1"), (["` 원점"], "원점"), (["0"], ""), (["Document", "settings"], "Document settings")):
        assert a.row_name(got) == want


def test_starting_programs(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(launch, "_open", lambda t, p=None: (seen.append((t, p)), True)[1])
    monkeypatch.setattr(launch, "find", lambda n: n)
    f = tmp_path / "a.csv"
    f.write_text("x")
    for x in ("powershell", "cmd", r"notepad D:\a.bat", "https://example.org", r"notepad D:\none.txt", "shell:startup", r"..\x"):
        with pytest.raises(Trouble):
            launch.start(x)
    assert not seen and launch.parts(r"엑셀 D:\표.csv") == ("excel", r"D:\표.csv") and launch.start("메모장") == "notepad"


def test_user_comes_first(monkeypatch):
    monkeypatch.setattr(drive, "idle", lambda: 0.0)
    t = time.time()
    with pytest.raises(Trouble, match="the user is using"):
        drive.polite(most=0.3)
    assert time.time() - t < 1
    monkeypatch.setattr(drive, "stop", lambda: True)
    from deepdive.llm import Stopped
    with pytest.raises(Stopped):
        drive._send(drive._key(0x41))
    drive._send(drive._key(0x41), always=True)  # keys are let go even then


def test_key_names(monkeypatch):
    sent = []
    monkeypatch.setattr(drive, "_send", lambda *x, always=False: sent.append([i.u.ki.wVk for i in x]))
    monkeypatch.setattr(drive.u32, "MapVirtualKeyW", lambda v, k: 1)
    assert drive.key("ctrl+shift+s") and sent == [[0x11, 0x10, 0x53], [0x53, 0x10, 0x11]] and not drive.key("win+r") and drive.VK["f12"] == 0x7B


def test_esc_twice():
    hits = []
    w = watch.Watch.__new__(watch.Watch)
    w.on_stop, w.last, w._esc = lambda: hits.append(1), 0.0, 0.0
    for vk, t in ((0x1B, 10.0), (0x1B, 12.0), (0x41, 12.1), (0x1B, 12.2)):
        w.press(vk, t)
    time.sleep(.05)
    assert not hits
    w.press(0x1B, 12.5)
    time.sleep(.1)
    assert hits == [1]


def test_hwp_letters():
    assert drive._hwp_breaks("참") and drive._hwp_breaks("길") and not drive._hwp_breaks("abc 한글")


def test_overlay_module_loads():
    from deepdive.win import overlay, picread
    assert overlay.Overlay and "OcrEngine" in picread.PS
