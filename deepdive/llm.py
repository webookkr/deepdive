"""The connection to the model: DeepSeek, any OpenAI-compatible address, a server on this computer, or Claude.
Only plain text answers are used (no tool calls, no JSON mode), so every one of them works the same way."""
from __future__ import annotations

import base64
import ipaddress
import json
import re
import threading
import time
from urllib.parse import urlsplit

import httpx

from . import config, keys


class Stopped(Exception):
    """The user stopped the work."""


class ModelError(Exception):
    """A message for the user; code names the kind of trouble for the screen."""

    def __init__(self, text: str, code: str = "model"):
        super().__init__(text)
        self.code = code


def loopback(host: str) -> bool:
    if (host or "").lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def endpoint(url: str, kind: str) -> str:
    """https only, except for this computer: a key and the screen text must not cross a network in the clear."""
    u = url.strip().rstrip("/")
    p = urlsplit(u)
    if p.scheme not in ("http", "https") or not p.hostname or p.username:
        raise ModelError(f"not a usable address: {url[:80]}", "address")
    if p.scheme == "http" and not loopback(p.hostname):
        raise ModelError("http:// is only allowed for this computer (127.0.0.1); use https://", "address")
    if kind == "local" and not loopback(p.hostname):
        raise ModelError("'Model on this computer' only takes an address on this computer (127.0.0.1)", "address")
    if kind == "anthropic":
        return u if u.endswith("/v1/messages") else re.sub(r"/v1$", "", u) + "/v1/messages"
    if u.endswith("/chat/completions"):
        return u
    if kind == "local" and not p.path:
        u += "/v1"
    return u + "/chat/completions"


def picture(jpeg: bytes) -> dict:
    return {"type": "image", "jpeg": base64.b64encode(jpeg).decode()}


def to_openai(system: str, msgs: list) -> list:
    out = [{"role": "system", "content": system}]
    for m in msgs:
        c = m["content"]
        out.append({"role": m["role"], "content": c if isinstance(c, str) else [{"type": "text", "text": p["text"]} if p["type"] == "text" else {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + p["jpeg"]}} for p in c]})
    return out


def to_claude(system: str, msgs: list) -> tuple:
    out = []
    for m in msgs:
        c = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
        out.append({"role": m["role"], "content": [{"type": "text", "text": p["text"]} if p["type"] == "text" else {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": p["jpeg"]}} for p in c]})
    if out:  # what was sent up to here is read from the cache next time
        out[-1]["content"][-1]["cache_control"] = {"type": "ephemeral"}
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}], out


class Model:
    def __init__(self, provider: str, model: str, url: str = "", effort: str = "low", images: bool = False, key: str | None = None, transport=None):
        info = config.PROVIDERS[provider]
        self.provider, self.model, self.kind, self.effort, self.images = provider, model.strip(), info["kind"], effort, images
        self.url = endpoint(url or info["url"], self.kind)
        self.key = keys.get(provider) if key is None else key
        if info["key"] and not self.key and provider != "other":
            raise ModelError("no API key yet", "key")
        if not self.model and self.kind != "local":
            raise ModelError("no model chosen", "nomodel")
        self.extra: dict = {}  # settings sent with every question (the small hand: no thinking, no chance)
        self.fixed: dict = {}  # settings this model refused, learnt from its answer
        local = loopback(urlsplit(self.url).hostname)
        self.http = httpx.Client(timeout=httpx.Timeout(300 if local else 120, connect=10), transport=transport, trust_env=not local, follow_redirects=False)

    # ---- what is sent
    def headers(self) -> dict:
        if self.kind == "anthropic":
            return {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        return {"authorization": f"Bearer {self.key}"} if self.key else {}

    def body(self, system: str, msgs: list, most: int) -> dict:
        if self.kind == "anthropic":
            s, m = to_claude(system, msgs)
            b = {"model": self.model, "max_tokens": most, "system": s, "messages": m, "stream": True, "output_config": {"effort": "high" if self.effort == "high" else "low"}}
        else:
            b = {"model": self.model or "default", "max_tokens": most, "messages": to_openai(system, msgs), "stream": True, "stream_options": {"include_usage": True}}
            if self.provider == "deepseek":
                b["thinking"] = {"type": "disabled" if self.effort == "off" else "enabled"}
                if self.effort != "off":
                    b["reasoning_effort"] = self.effort
            else:
                b["reasoning_effort"] = "high" if self.effort == "high" else "low"
        if self.extra:
            b.pop("reasoning_effort", None)
            b.update(self.extra)
        for k, new in self.fixed.items():
            if k in b:
                v = b.pop(k)
                if new:
                    b[new] = v
        return b

    def _learn(self, b: dict, err: str) -> bool:
        """A 400 that names a setting: leave it out or use its other name, then ask again."""
        if "max_tokens" in b and "max_completion_tokens" in err:
            self.fixed["max_tokens"] = "max_completion_tokens"
            return True
        for k in ("reasoning_effort", "stream_options", "output_config", "thinking", "chat_template_kwargs"):
            if k in b and (k in err or k in ("reasoning_effort", "output_config") and re.search("reasoning|effort", err, re.I)):
                self.fixed[k] = None
                return True
        return False

    # ---- asking
    def ask(self, system: str, msgs: list, most: int = 8000, stop=None, on_text=None) -> tuple:
        """(text, usage). stop() is looked at ten times a second, also while the model is silent."""
        box: dict = {}
        cut = threading.Event()

        def go():
            try:
                box["got"] = self._ask(system, msgs, most, cut, on_text)
            except BaseException as e:  # noqa: BLE001 handed to the caller below
                box["err"] = e
        t = threading.Thread(target=go, daemon=True)
        t.start()
        while t.is_alive():
            t.join(0.1)
            if stop and stop():
                cut.set()
                raise Stopped
        if "err" in box:
            raise box["err"]
        return box["got"]

    def _ask(self, system: str, msgs: list, most: int, cut: threading.Event, on_text) -> tuple:
        wait, learnt, busy = 1.0, 0, 0
        while True:
            b = self.body(system, msgs, most)
            try:
                with self.http.stream("POST", self.url, json=b, headers=self.headers()) as r:
                    if r.status_code != 200:
                        err = r.read().decode("utf-8", "replace")
                        if r.status_code in (400, 422) and learnt < 5 and self._learn(b, err):
                            learnt += 1
                            continue
                        if r.status_code in (429, 500, 502, 503, 504, 529) and busy < 4:
                            busy += 1
                            if cut.wait(min(20.0, wait)):
                                raise Stopped
                            wait *= 2
                            continue
                        raise self._trouble(r.status_code, err)
                    try:
                        text, use, end = self._read(r, cut, on_text)
                    except ModelError as e:  # a local server could not read what its model wrote: ask again
                        if e.code != "format" or busy >= 4:
                            raise
                        busy += 1
                        continue
            except httpx.ConnectError:
                raise ModelError("the model server does not answer: " + urlsplit(self.url).netloc, "offline") from None
            except httpx.HTTPError as e:
                if busy < 2 and not cut.is_set():
                    busy += 1
                    continue
                raise ModelError(f"the connection broke: {type(e).__name__}", "offline") from None
            if end in ("length", "max_tokens") and not text.strip():  # everything went into thinking
                raise ModelError("the model used up its answer length before saying anything; choose less thinking", "length")
            if end in ("content_filter", "refusal"):
                raise ModelError("the model service refused this request", "refused")
            return text.strip(), use

    def _read(self, r, cut, on_text) -> tuple:
        text, use, end, shown = "", {"input": 0, "cached": 0, "written": 0, "output": 0, "usd": None}, "", 0.0
        for ln in r.iter_lines():
            if cut.is_set():
                raise Stopped
            if not ln.startswith("data:"):
                continue
            raw = ln[5:].strip()
            if raw == "[DONE]":
                break
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if d.get("type") == "error" or d.get("error"):
                raise self._trouble(500, json.dumps(d.get("error") or d))
            if self.kind == "anthropic":
                t = d.get("type")
                if t == "message_start":
                    u = d["message"].get("usage") or {}
                    use["cached"], use["written"] = u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0
                    use["input"] = (u.get("input_tokens") or 0) + use["cached"] + use["written"]
                elif t == "content_block_delta" and d["delta"].get("type") == "text_delta":
                    text += d["delta"]["text"]
                elif t == "message_delta":
                    end = d["delta"].get("stop_reason") or end
                    use["output"] = (d.get("usage") or {}).get("output_tokens") or use["output"]
            else:
                for c in (d.get("choices") or [])[:1]:
                    text += (c.get("delta") or {}).get("content") or ""
                    end = c.get("finish_reason") or end
                if u := d.get("usage"):
                    det = u.get("prompt_tokens_details") or {}
                    use.update(input=u.get("prompt_tokens") or 0, output=u.get("completion_tokens") or 0, usd=u.get("cost") if self.provider == "openrouter" else None,
                               cached=u.get("prompt_cache_hit_tokens") if u.get("prompt_cache_hit_tokens") is not None else det.get("cached_tokens") or 0)
            if on_text and time.time() - shown > 0.4:
                shown = time.time()
                on_text(text)
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S), use, end

    def _trouble(self, code: int, err: str) -> ModelError:
        m = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', err)
        said = (m[1] if m else err)[:300]
        if self.key:
            said = said.replace(self.key, "****")
        if "does not match the expected" in said:
            return ModelError(f"the model server could not read the answer of its model: {said}", "format")
        if code == 401 or code == 403:
            return ModelError(f"the key was not accepted ({code})", "badkey")
        if code == 402:
            return ModelError("the balance of the API account is used up (402)", "balance")
        if code == 404:
            return ModelError(f"no such model or address (404): {said}", "nomodel")
        if re.search(r"image|vision|multimodal|mmproj", said, re.I):
            return ModelError(f"this model does not take pictures: {said}", "noimages")
        if re.search(r"context|too long|exceeds?", said, re.I) and code in (400, 413, 422, 500):
            return ModelError(f"the text is too long for this model: {said}", "toolong")
        return ModelError(f"the model service answered {code}: {said}", "model")

    def models(self) -> list:
        """The names the service offers (for the list on the settings page)."""
        base = re.sub(r"/(chat/completions|messages)$", "", self.url)
        try:
            r = self.http.get(base + "/models", headers=self.headers(), timeout=10)
        except httpx.HTTPError:
            raise ModelError("the model server does not answer: " + urlsplit(self.url).netloc, "offline") from None
        if r.status_code != 200:
            raise self._trouble(r.status_code, r.text)
        try:
            return [str(m["id"]) for m in r.json().get("data") or []][:500]
        except (ValueError, KeyError, TypeError, AttributeError):
            return []


def colours() -> bytes:
    """A small test picture: a red and a green box."""
    import io

    from PIL import Image, ImageDraw
    im = Image.new("RGB", (640, 360), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([60, 60, 240, 160], fill="red")
    d.rectangle([380, 200, 580, 300], fill="green")
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


def check(m: Model) -> dict:
    """The connection test: does it answer, does it see. Two very small questions."""
    t = time.time()
    out = {"ok": False, "sees": False, "seconds": 0, "error": "", "code": "", "used": []}
    try:
        a, u = m.ask("Answer with one word.", [{"role": "user", "content": "Write the word ready."}], 2000)
        out.update(ok="ready" in a.lower(), seconds=round(time.time() - t, 1))
        out["used"].append(u)
        if not out["ok"]:
            out["error"] = a[:200]
            return out
    except ModelError as e:
        out.update(error=str(e), code=e.code)
        return out
    try:
        a, u = m.ask("Answer with the colour words only.", [{"role": "user", "content": [{"type": "text", "text": "Which two colours are the boxes in this picture?"}, picture(colours())]}], 2000)
        out["used"].append(u)
        out["sees"] = "red" in a.lower() and "green" in a.lower()
    except ModelError:
        pass
    return out
