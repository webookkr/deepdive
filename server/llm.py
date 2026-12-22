"""모델 연결 통로: 자기 모델(로컬 서버)이나 API 를 딥다이브에 붙인다.

설정은 server/config.toml (config.example.toml 을 복사). 같은 이름의 환경 변수가 있으면 환경 변수가 먼저다.
역할마다 따로 붙일 수 있다: planner(플레이어, 기본), director(감독), ground(위치 찾기), helper(화면 감시), whisper(받아쓰기)

kind
  llamacpp   llama.cpp 서버. 답 앞부분 미리 채우기, 자리 고정(id_slot), 미리 읽기·미리 생각까지 다 쓴다 (만든 사람이 쓰는 방식)
  openai     OpenAI 형식(chat/completions)을 받는 곳: OpenAI, OpenRouter, vLLM, LM Studio, Ollama 등
  anthropic  Claude API (공식 anthropic SDK)
"""
from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path

import httpx

ROLES = ("planner", "director", "ground", "helper", "whisper")
KINDS = ("llamacpp", "openai", "anthropic")
LOCAL_ONLY = ("id_slot", "cache_prompt", "chat_template_kwargs")  # llama.cpp·vLLM 전용 → 다른 곳에는 안 보냄
API_MIN_TOKENS = 4000  # 생각하는 모델은 답이 짧아도 토큰을 더 씀 (30 이면 답이 비어서 옴)
CONFIG = Path(os.environ.get("DEEPDIVE_CONFIG", Path(__file__).with_name("config.toml")))


def _load() -> dict:
    if not CONFIG.exists():
        return {}
    import tomllib
    with CONFIG.open("rb") as f:
        return tomllib.load(f)


def _url(u: str, tail: str) -> str:
    """https://…/v1 까지만 적어도 되게."""
    u = u.strip().rstrip("/")
    return u if not u or u.endswith(tail) else u + tail


class Role:
    def __init__(self, name: str, cfg: dict, base: "Role | None" = None):
        env = lambda k: os.environ.get(f"{name.upper()}_{k}")  # noqa: E731
        c = cfg.get(name) or {}
        own = bool(c or env("URL") or env("KIND") or env("MODEL"))
        up = base if own and base and not (env("URL") or c.get("url") or env("KIND") or c.get("kind")) else None  # 모델 이름만 적으면 나머지는 planner 것
        self.name, self.base = name, (None if own else base)
        self.kind = env("KIND") or c.get("kind") or (up.kind if up else "llamacpp")
        if self.kind not in KINDS:
            raise SystemExit(f"config: [{name}] kind 는 {', '.join(KINDS)} 중 하나여야 합니다 (지금: {self.kind})")
        tail = "/audio/transcriptions" if name == "whisper" else "/chat/completions"
        self.url = env("URL") or c.get("url") or (up.url if up else "")
        self.url = self.url if self.kind == "anthropic" else _url(self.url, tail)
        self.model = env("MODEL") or c.get("model") or ""
        key_env = c.get("api_key_env") or ""
        self.key = env("API_KEY") or c.get("api_key") or (os.environ.get(key_env, "") if key_env else "") or (up.key if up else "")
        if key_env and not self.key:
            print(f"config: [{name}] 환경 변수 {key_env} 가 비어 있습니다")
        self.effort = env("EFFORT") or c.get("effort") or "low"
        self.fixed: dict = {}  # 이 모델이 거절한 매개변수와 바꾼 이름 (한 번 배우면 계속 씀)
        self.client = None

    @property
    def use(self) -> "Role":
        return self.base or self


class LLM:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        cfg = _load()
        self.cfg = cfg
        self.planner = Role("planner", cfg)
        if not self.planner.url and self.planner.kind != "anthropic":
            raise SystemExit("모델이 정해지지 않았습니다. server/config.example.toml 을 config.toml 로 복사해 [planner] 를 채우세요.")
        if not self.planner.model:
            raise SystemExit("config: [planner] model 이 비어 있습니다.")
        self.roles = {"planner": self.planner, **{n: Role(n, cfg, self.planner) for n in ("director", "ground", "helper")}}
        self.whisper = Role("whisper", cfg) if (cfg.get("whisper") or os.environ.get("WHISPER_URL")) else None

    def role(self, name: str) -> Role:
        return self.roles[name].use

    def local(self, name: str = "planner") -> bool:
        """미리 채우기·미리 읽기·미리 생각을 써도 되는 곳인가 (API 에서는 안 되거나 그때마다 돈이 든다)."""
        return self.role(name).kind == "llamacpp"

    # ---- 보낼 내용 다듬기
    def _body(self, r: Role, body: dict) -> dict:
        b = {**body, "model": r.model}
        if r.kind == "llamacpp":
            return b
        for k in LOCAL_ONLY:
            b.pop(k, None)
        msgs = [{k: v for k, v in m.items() if k != "recipient"} for m in b["messages"]]
        while len(msgs) > 1 and msgs[-1]["role"] == "assistant":
            msgs.pop()  # 답 앞부분 미리 채우기는 여기서는 안 됨
        b["messages"] = msgs
        b["max_tokens"] = max(int(b.get("max_tokens") or 0), API_MIN_TOKENS)
        b["reasoning_effort"] = r.effort
        for k, new in r.fixed.items():
            if k in b:
                v = b.pop(k)
                if new:
                    b[new] = v
        return b

    @staticmethod
    def _learn(r: Role, b: dict, err: str) -> bool:
        """400 이 어떤 매개변수 때문인지 글에서 찾아 빼거나 이름을 바꾼다. 바꿨으면 True(다시 보냄)."""
        if "max_tokens" in b and "max_completion_tokens" in err:
            r.fixed["max_tokens"] = "max_completion_tokens"
            return True
        for k in ("temperature", "reasoning_effort"):
            if k in b and (k in err or (k == "reasoning_effort" and "reasoning" in err)):
                r.fixed[k] = None
                return True
        return False

    def _headers(self, r: Role) -> dict:
        return {"authorization": f"Bearer {r.key}"} if r.key else {}

    # ---- 한 번에 받기 (답은 OpenAI 모양)
    async def post(self, name: str, body: dict, timeout=None):
        r = self.role(name)
        if r.kind == "anthropic":
            text = ""
            async with self.stream(name, body) as s:
                async for t in s.texts():
                    text += t
            return Reply(200, {"choices": [{"message": {"content": text}}]})
        kw = {"timeout": timeout} if timeout else {}
        for _ in range(4):
            b = self._body(r, body)
            res = await self.http.post(r.url, json=b, headers=self._headers(r), **kw)
            if res.status_code == 400 and r.kind == "openai" and self._learn(r, b, res.text):
                continue
            break
        return res

    # ---- 흘려 받기. async with llm.stream(역할, body) as s: s.status_code / s.aread() / s.aiter_lines()
    @contextlib.asynccontextmanager
    async def stream(self, name: str, body: dict):
        r = self.role(name)
        if r.kind == "anthropic":
            async with self._claude(r, body) as s:
                yield s
            return
        for i in range(4):
            b = {**self._body(r, body), "stream": True}
            async with self.http.stream("POST", r.url, json=b, headers=self._headers(r)) as res:
                if res.status_code == 400 and r.kind == "openai" and i < 3 and self._learn(r, b, (await res.aread()).decode("utf-8", "replace")):
                    continue
                yield res
                return

    # ---- Claude
    @contextlib.asynccontextmanager
    async def _claude(self, r: Role, body: dict):
        import anthropic
        if r.client is None:
            kw = {"api_key": r.key} if r.key else {}  # 비어 있으면 SDK 가 ANTHROPIC_API_KEY 나 로그인 정보를 찾는다
            if r.url:
                kw["base_url"] = r.url
            r.client = anthropic.AsyncAnthropic(**kw)
        if body.get("tools"):
            raise RuntimeError("Claude 연결은 FAST=1(기본) 방식에서만 됩니다")
        system, msgs = to_claude(self._body(r, body)["messages"])
        async with r.client.messages.stream(model=r.model, max_tokens=max(int(body.get("max_tokens") or 0), API_MIN_TOKENS),
                                            system=system, messages=msgs, output_config={"effort": r.effort}) as st:
            yield ClaudeStream(st)

    async def transcribe(self, wav: bytes, prompt: str, language: str = "ko") -> str:
        w = self.whisper
        if w is None:
            raise RuntimeError("받아쓰기 서버가 없습니다. config.toml 의 [whisper] 를 채우거나 채팅창으로 지시하세요")
        res = await self.http.post(w.url, files={"file": ("a.wav", wav, "audio/wav")}, headers=self._headers(w),
                                   data={"language": language, "model": w.model or "whisper-1", "prompt": prompt})
        res.raise_for_status()
        return (res.json().get("text") or "").strip()


class Reply:
    """httpx 응답처럼 쓰는 답."""
    def __init__(self, status: int, data: dict):
        self.status_code, self._d = status, data
        self.text = json.dumps(data, ensure_ascii=False)
        self.content = self.text.encode()

    def json(self):
        return self._d

    def raise_for_status(self):
        return self


class ClaudeStream:
    status_code = 200

    def __init__(self, st):
        self.st = st

    async def texts(self):
        async for t in self.st.text_stream:
            yield t
        final = await self.st.get_final_message()
        if final.stop_reason == "refusal":
            raise RuntimeError("Claude 가 이 요청을 거절했습니다 (stop_reason: refusal)")

    async def aread(self) -> bytes:
        return b""

    async def aiter_lines(self):
        async for t in self.texts():
            yield "data: " + json.dumps({"choices": [{"delta": {"content": t}}]}, ensure_ascii=False)
        yield "data: [DONE]"


def to_claude(messages: list) -> tuple[list, list]:
    """OpenAI 모양 메시지 → Claude 의 (system, messages)."""
    system, out = [], []
    for m in messages:
        c = m.get("content")
        parts = [{"type": "text", "text": c}] if isinstance(c, str) else (c or [])
        blocks = []
        for p in parts:
            if p.get("type") == "text" and p.get("text"):
                blocks.append({"type": "text", "text": p["text"]})
            elif p.get("type") == "image_url":
                d = re.match(r"data:(image/\w+);base64,(.*)$", p["image_url"]["url"], re.S)
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": d.group(1), "data": d.group(2)} if d
                               else {"type": "url", "url": p["image_url"]["url"]}})
        if not blocks:
            continue
        if m["role"] == "system":
            system += blocks
        else:
            out.append({"role": m["role"], "content": blocks})
    if system:
        system[-1] = {**system[-1], "cache_control": {"type": "ephemeral"}}  # 매번 같은 규칙 글은 저장해 두고 싸게 읽음
    return system, out


async def _check() -> None:
    """python llm.py — 적은 모델마다 그림 한 장을 보내, 붙는지·그림을 보는지·위치를 맞히는지 본다 (API 면 아주 조금 돈이 든다)."""
    import base64
    import io
    import time

    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1280, 720), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([900, 500, 1000, 540], fill="green")
    d.rectangle([200, 150, 300, 190], fill="red")
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    img = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()}}
    async with httpx.AsyncClient(timeout=120) as http:
        llm = LLM(http)
        for name, ask in (("planner", "Which two colours are the rectangles? Answer with the two colour words only."),
                          ("director", "Which two colours are the rectangles? Answer with the two colour words only."),
                          ("ground", "Locate the UI element for: the green rectangle\nAnswer with the center point as (x, y) on a 0-1000 scale.")):
            r, t = llm.role(name), time.time()
            print(f"[{name}] {r.kind} {r.model}")
            try:
                out = ""
                body = {"temperature": 0, "max_tokens": 200, "reasoning_effort": "low",
                        "messages": [{"role": "user", "content": [img, {"type": "text", "text": ask}]}]}
                async with llm.stream(name, body) as s:
                    if s.status_code != 200:
                        raise RuntimeError(f"{s.status_code}: {(await s.aread())[:300]!r}")
                    async for raw in s.aiter_lines():
                        if raw.startswith("data:") and raw[5:].strip() != "[DONE]":
                            ch = json.loads(raw[5:]).get("choices") or [{}]
                            out += (ch[0].get("delta") or {}).get("content") or ""
                if name == "ground":
                    m = re.search(r"(\d+)\D+(\d+)", out)
                    ok = bool(m) and abs(int(m.group(1)) - 742) < 40 and abs(int(m.group(2)) - 722) < 40
                    why = "정답은 (742, 722) 근처"
                else:
                    ok = "red" in out.lower() and "green" in out.lower()
                    why = "red, green 이 나와야 함"
                print(f"  {'됨' if ok else '안 맞음'} ({time.time() - t:.1f}초): {out.strip()[:120]!r}" + ("" if ok else f"  ← {why}"))
            except Exception as e:  # noqa: BLE001
                print("  붙지 못함:", repr(e)[:300])


if __name__ == "__main__":
    import asyncio
    asyncio.run(_check())
