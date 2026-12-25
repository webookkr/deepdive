"""Speech to text through an API. Off unless the user turns it on; the recording is sent once and not stored."""
from __future__ import annotations

import httpx

from . import keys
from .llm import ModelError, endpoint


def transcribe(wav: bytes, s: dict, transport=None) -> str:
    """DeepSeek has a speech address of its own (WAV or Ogg Opus, up to 120 seconds and 8 MiB); others take the OpenAI form."""
    if len(wav) > 8 * 1024 * 1024:
        raise ModelError("the recording is too long", "toolong")
    p = s["provider"]
    deep = p == "deepseek" and not s["voice_url"]
    if deep:
        url, data, key = "https://api.deepseek.com/v1/tools/asr", {}, keys.get(p)
    else:
        base = s["voice_url"] or s["url"]
        if not base or p == "claude" and not s["voice_url"]:
            from .config import PROVIDERS
            base = PROVIDERS[p]["url"] if PROVIDERS[p]["kind"] != "anthropic" else ""
        if not base:
            raise ModelError("write the address of a speech service in the settings", "address")
        url = endpoint(base, "openai").removesuffix("/chat/completions") + "/audio/transcriptions"
        data, key = {"model": s["voice_model"] or "whisper-1", "language": s["lang"]}, keys.get("voice") or ("" if s["voice_url"] else keys.get(p))
    try:
        with httpx.Client(timeout=60, transport=transport) as h:
            r = h.post(url, files={"file": ("speech.wav", wav, "audio/wav")}, data=data, headers={"authorization": f"Bearer {key}"} if key else {})
    except httpx.HTTPError as e:
        raise ModelError(f"the speech service does not answer ({type(e).__name__})", "offline") from None
    if r.status_code != 200:
        raise ModelError(f"the speech service answered {r.status_code}", "badkey" if r.status_code in (401, 403) else "model")
    return (r.json().get("text") or "").strip()
