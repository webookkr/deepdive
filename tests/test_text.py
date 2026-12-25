"""Reading answers, files, prices, settings, keys. No browser, no Windows."""
import json
import os
import sys
import time
import zipfile
from datetime import datetime, timezone

import pytest

from deepdive import commands as c
from deepdive import config, files, filetext, keys, prices, prompts


@pytest.mark.parametrize("text,want", [
    ("# Opening\nopen www.a.org\nread", ["open www.a.org", "read"]),
    ("```\nclick 3\n```", ["click 3"]),
    ("- `click 3 double`", ["click 3 double"]),
    ("# 로그인합니다.type 1 kim", ["type 1 kim"]),
    ("로그인하겠습니다.type 1 kim", ["type 1 kim"]),
    ("type 4 first line\nsecond line\nclick 5", ["type 4 first line\\nsecond line", "click 5"]),
    ("type 4 Dear all\nsee you\nadd 5 x", ["type 4 Dear all\\nsee you", "add 5 x"]),
    ("say The answer is 5.\n- one\n- two\ndone", ["say The answer is 5.\none\ntwo", "done"]),
    ("CLICK 4", ["click 4"]),
    ("I think this is hard", []),
])
def test_commands(text, want):
    assert c.commands(text) == want


def test_word():
    assert c.word("# 공지 목록을 봅니다\nclick 3") == "공지 목록을 봅니다"
    assert c.word("click 3") == ""
    assert c.word("# 로그인합니다.type 1 kim") == "로그인합니다."


@pytest.mark.parametrize("text,want", [
    (r"D:\desk\night\new.txt", r"D:\desk\night\new.txt"), (r"D:\my files\night\new.txt", r"D:\my files\night\new.txt"),
    (r"milk\nbread", "milk\nbread"), (r"first\nD:\new\n.txt end", "first\n" + r"D:\new\n.txt end"), (r"\\srv\new\n.txt", r"\\srv\new\n.txt")])
def test_line_breaks_and_paths(text, want):
    assert c.lines_of(text) == want


def test_wanted_files():
    assert files.wanted(r"D:\x\매출.csv 를 열어서 정렬하고 D:\x\매출정렬.xlsx 로 저장해 줘") == [r"D:\x\매출정렬.xlsx"]
    assert files.wanted(r"write a poem and save it as C:\t\poem.txt please") == [r"C:\t\poem.txt"]
    assert files.wanted("what is the weather") == []


def test_saved_files(tmp_path):
    f = tmp_path / "a.txt"
    assert files.saved(str(f)).startswith("MISSING")
    f.write_text("hello")
    assert files.saved(str(f)).startswith("SAVED") and "hello" in files.report(str(f))
    os.utime(f, (1, 1))
    assert files.saved(str(f), time.time()).startswith("OLD FILE") and "hello" not in files.report(str(f), time.time())


def test_file_type_and_window():
    assert files.clash(r"D:\x\report.hwp", "한글 표준 문서 (*.hwpx)") and not files.clash(r"D:\x\report.hwp", "한글 문서 (*.hwp)")
    assert not files.clash("report.hwp", "All (*.*)") and not files.clash("report", "x (*.hwp)")
    g = r"D:\desk\plan.xlsx 를 열고 합계를 알려 줘"
    assert files.not_yet(g, "other.xlsx - Excel") == "plan.xlsx" and files.not_yet(g, "plan.xlsx - Excel") == "" and files.not_yet(r"open D:\a\b.txt and sum up", "Untitled - Notepad") == "b.txt"


def test_reads_office_files(tmp_path):
    x = tmp_path / "a.xlsx"
    with zipfile.ZipFile(x, "w") as z:
        z.writestr("xl/sharedStrings.xml", "<x:sst><x:si><x:t>low</x:t></x:si><x:si><x:t>sea &amp; isle</x:t></x:si></x:sst>")
        z.writestr("xl/worksheets/sheet1.xml", '<x:row><x:c r="A1" s="1"/><x:c r="B1" t="s"><x:v>0</x:v></x:c></x:row><x:row><x:c r="A2" t="s"><x:v>1</x:v></x:c><x:c r="B2"><x:v>-6</x:v></x:c></x:row>')
    assert "(empty) | low\nsea & isle | -6" in filetext.text(str(x))
    d = tmp_path / "a.docx"
    with zipfile.ZipFile(d, "w") as z:
        z.writestr("word/document.xml", "<w:p><w:r><w:t>Hello</w:t></w:r></w:p><w:p><w:r><w:t>world</w:t></w:r></w:p>")
    assert filetext.text(str(d)) == "Hello\nworld"
    assert filetext.text(str(tmp_path / "none.hwp")) == ""


def test_deepseek_prices():
    peak, calm, weekend = datetime(2026, 12, 23, 2, tzinfo=timezone.utc), datetime(2026, 12, 23, 5, tzinfo=timezone.utc), datetime(2026, 12, 26, 2, tzinfo=timezone.utc)
    assert prices.peak(peak) and not prices.peak(calm) and not prices.peak(weekend)
    assert prices.of("deepseek", "deepseek-flash", None, calm)[:3] == pytest.approx((0.15, 0.003, 0.6))
    assert prices.of("deepseek", "deepseek-v4-pro", None, peak)[:3] == pytest.approx((1.32, 0.044, 3.96))
    m = prices.Meter()
    m.add("deepseek", "deepseek-flash", {"input": 1_000_000, "cached": 900_000, "output": 100_000}, calm)
    assert m.usd == pytest.approx(0.1 * 0.15 + 0.9 * 0.003 + 0.1 * 0.6) and not m.unknown


def test_other_prices():
    m = prices.Meter()
    m.add("openai", "x", {"input": 10, "cached": 0, "output": 1})
    assert m.unknown and m.usd == 0 and m.tokens == 11
    m = prices.Meter({"openai/x": [1, 0.1, 2]})
    m.add("openai", "x", {"input": 1000, "cached": 500, "output": 100})
    assert m.usd == pytest.approx((500 + 50 + 200) / 1e6)
    m = prices.Meter()
    m.add("openrouter", "x", {"input": 10, "cached": 0, "output": 1, "usd": 0.002})
    assert m.usd == 0.002 and not m.unknown
    m = prices.Meter()
    m.add("claude", "claude-sonnet-5-6", {"input": 1000, "cached": 700, "written": 200, "output": 50})
    assert m.usd == pytest.approx((100 * 2 + 700 * .1 + 200 * 2.5 + 50 * 10) / 1e6)
    m.add("local", "any", {"input": 1000, "cached": 0, "output": 50})
    assert not m.unknown


def test_settings(home):
    s = config.load()
    assert s["provider"] == "deepseek" and s["log"] is False and s["voice"] == "off" and s["accepted"] is False
    config.merge(s, {"provider": "local", "lang": "xx", "max_steps": 9999, "nonsense": 1, "block": ["A.com ", ""], "prices": {"a/b": [1, 2, 3], "bad": [1]}, "player": {"on": 1, "provider": "nope"}})
    assert s["provider"] == "local" and s["lang"] == "ko" and s["max_steps"] == 200 and "nonsense" not in s and s["block"] == ["a.com"] and s["prices"] == {"a/b": [1, 2, 3]} and s["player"]["on"] and s["player"]["provider"] == "deepseek"
    config.save(s)
    assert config.load() == s


def test_which_models_see():
    s = config.load()
    assert config.sees(s)
    s["model"] = "deepseek-v4-pro"
    assert not config.sees(s)
    s["model"] = "meta/muse-glimmer-1.5"
    assert config.sees(s)
    s["model"], s["sees"] = "something", True
    assert config.sees(s) and not config.sees(s, "deepseek", "deepseek-v4-pro")


@pytest.mark.skipif(sys.platform == "win32", reason="the real key store")
def test_keys_stay_out_of_files(home):
    keys.put("deepseek", " sk-test-000 ")
    s = config.load()
    config.save(s)
    assert keys.get("deepseek") == "sk-test-000" and "sk-test" not in (home / "settings.json").read_text()
    with pytest.raises(ValueError):
        keys.put("deepseek", "two words")
    keys.put("deepseek", "")
    assert keys.get("deepseek") == ""


def test_prompt_is_steady():
    a, b = prompts.system("ko", False), prompts.system("ko", False)
    assert a == b and time.strftime("%Y") not in a and "tap x y" not in a and "tap x y" in prompts.system("en", True) and "{" + "language}" not in a and "{name}" in a


def test_both_languages_have_the_same_words():
    t = (config.Path(prompts.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")
    ko, en = t.split("const TX={ko:", 1)[1].split("\nconst $=", 1)[0].split("\nen:", 1)
    import re
    names = lambda x: set(re.findall(r"(?:^|[,{\n])([a-z0-9]+):", re.sub(r"'(?:[^'\\]|\\.)*'", "''", x)))  # noqa: E731
    assert names(ko) == names(en) and json.dumps(sorted(names(ko)))
