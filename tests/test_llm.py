"""Every kind of connection against the stand-in service."""
import threading
import time

import httpx
import pytest

from deepdive import config, keys, llm, voice

ASK = [{"role": "user", "content": "hi"}]


def model(fake, provider="other", name="m", **k):
    return llm.Model(provider, name, fake.url if provider in ("local", "claude") else fake.url + "/v1", key=k.pop("key", "sk-1"), **k)


def test_openai_shape(fake):
    fake.answers = ["hello world"]
    a, u = model(fake).ask("sys", ASK)
    b = fake.asked[0]
    assert a == "hello world" and u == {"input": 1000, "cached": 800, "written": 0, "output": 50, "usd": None}
    assert fake.paths == ["/v1/chat/completions"] and fake.heads[0]["authorization"] == "Bearer sk-1" and b["messages"][0] == {"role": "system", "content": "sys"} and b["stream"] and "tools" not in b and "response_format" not in b


def test_deepseek_settings(fake):
    for effort, want in (("off", {"type": "disabled"}), ("low", {"type": "enabled"})):
        llm.Model("deepseek", "deepseek-flash", fake.url, effort, key="k").ask("s", ASK)
        assert fake.asked[-1]["thinking"] == want and fake.asked[-1].get("reasoning_effort") == (None if effort == "off" else "low")
    assert fake.paths[0] == "/chat/completions"
    assert llm.Model("deepseek", "deepseek-flash", key="k").url == "https://api.deepseek.com/chat/completions"


def test_claude_shape(fake):
    fake.answers = ["hello claude"]
    a, u = model(fake, "claude", "claude-haiku-5-5").ask("sys", [{"role": "user", "content": [{"type": "text", "text": "see"}, llm.picture(b"jpg")]}])
    b = fake.asked[0]
    assert a == "hello claude" and u["input"] == 1000 and u["cached"] == 700 and u["written"] == 200 and u["output"] == 50
    assert fake.paths == ["/v1/messages"] and fake.heads[0]["x-api-key"] == "sk-1" and b["system"][0]["cache_control"] and b["messages"][0]["content"][1]["source"]["data"] == "anBn" and b["messages"][-1]["content"][-1]["cache_control"]


def test_model_on_this_computer(fake):
    m = llm.Model("local", "", fake.url, images=True)
    m.ask("s", [{"role": "user", "content": [{"type": "text", "text": "see"}, llm.picture(b"jpg")]}])
    assert fake.paths == ["/v1/chat/completions"] and "authorization" not in fake.heads[0] and fake.asked[0]["messages"][1]["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,anBn"
    assert m.models() == ["test-model"] and llm.Model("local", "", key="").url == "http://127.0.0.1:8080/v1/chat/completions"


@pytest.mark.parametrize("p,u", [("local", "http://192.0.2.7:8080"), ("local", "https://example.org"), ("other", "http://example.org/v1"), ("other", "ftp://x"), ("other", "https://me:pw@example.org"), ("other", "")])
def test_addresses_that_are_refused(p, u):
    with pytest.raises(llm.ModelError) as e:
        llm.Model(p, "m", u, key="k") if u else llm.Model(p, "m", key="k")
    assert e.value.code == "address"


def test_learns_what_a_model_does_not_know(fake):
    fake.answers = [(400, {"error": {"message": "Unsupported parameter: max_tokens, use max_completion_tokens"}}), (400, {"error": {"message": "reasoning_effort is not supported"}}), "fine", "again"]
    m = model(fake)
    assert m.ask("s", ASK)[0] == "fine" and m.ask("s", ASK)[0] == "again"
    assert "max_completion_tokens" in fake.asked[-1] and "max_tokens" not in fake.asked[-1] and "reasoning_effort" not in fake.asked[-1] and len(fake.asked) == 4


@pytest.mark.parametrize("code,msg,want", [(401, "bad key sk-1", "badkey"), (402, "no balance", "balance"), (404, "model", "nomodel"), (400, "image input is not supported", "noimages"), (400, "exceeds the context size", "toolong")])
def test_errors_have_a_plain_name_and_no_key(fake, code, msg, want):
    fake.answers = [(code, {"error": {"message": msg}})]
    with pytest.raises(llm.ModelError) as e:
        model(fake).ask("s", ASK)
    assert e.value.code == want and "sk-1" not in str(e.value)


def test_busy_service_is_asked_again(fake):
    fake.answers = [(503, {"error": {"message": "busy"}}), "ok now"]
    assert model(fake).ask("s", ASK)[0] == "ok now"


def test_stop_while_the_model_is_silent(fake):
    fake.slow, fake.answers = 5, ["late"]
    ev = threading.Event()
    threading.Timer(0.3, ev.set).start()
    t = time.time()
    with pytest.raises(llm.Stopped):
        model(fake).ask("s", ASK, stop=ev.is_set)
    assert time.time() - t < 1.5


def test_nothing_there():
    with pytest.raises(llm.ModelError) as e:
        llm.Model("local", "", "http://127.0.0.1:9").ask("s", ASK)
    assert e.value.code == "offline"


def test_no_key(fake):
    with pytest.raises(llm.ModelError) as e:
        llm.Model("deepseek", "deepseek-flash")
    assert e.value.code == "key"


def test_connection_check(fake):
    fake.answers = ["Ready.", "Red and green"]
    r = llm.check(model(fake))
    assert r["ok"] and r["sees"] and len(r["used"]) == 2
    fake.answers = ["ready", (400, {"error": {"message": "no image support"}})]
    r = llm.check(model(fake))
    assert r["ok"] and not r["sees"]


def test_speech(fake, monkeypatch):
    s = config.load()
    keys.put("deepseek", "sk-2")
    got = {}

    def answer(req):
        got.update(url=str(req.url), auth=req.headers["authorization"], body=req.read())
        return httpx.Response(200, json={"text": " open the news "})
    assert voice.transcribe(b"RIFFxx", s, httpx.MockTransport(answer)) == "open the news"
    assert got["url"] == "https://api.deepseek.com/v1/tools/asr" and got["auth"] == "Bearer sk-2" and b'name="file"' in got["body"]
    s.update(provider="local", voice_url=fake.url + "/v1")
    assert voice.transcribe(b"RIFFxx", s) == "hello there" and fake.paths[-1] == "/v1/audio/transcriptions" and "authorization" not in fake.heads[-1]
