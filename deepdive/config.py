"""Settings. Kept in the user's own profile, never in the project folder. API keys are not here (see keys.py)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

HOME = Path(os.environ.get("DEEPDIVE_HOME") or Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "DeepDive")

# images: True = known to accept pictures, False = known not to, None = depends on the model the user picks
PROVIDERS = {
    "deepseek": {"name": "DeepSeek", "kind": "openai", "url": "https://api.deepseek.com", "models": ["deepseek-flash", "deepseek-v4-pro"], "key": True, "key_page": "https://platform.deepseek.com/api_keys"},
    "local": {"name": "내 컴퓨터의 모델 / Model on this computer", "kind": "local", "url": "http://127.0.0.1:8080", "models": [], "key": False, "key_page": ""},
    "openrouter": {"name": "OpenRouter", "kind": "openai", "url": "https://openrouter.ai/api/v1", "models": [], "key": True, "key_page": "https://openrouter.ai/settings/keys"},
    "openai": {"name": "OpenAI", "kind": "openai", "url": "https://api.openai.com/v1", "models": [], "key": True, "key_page": "https://platform.openai.com/api-keys"},
    "gemini": {"name": "Google Gemini", "kind": "openai", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "models": [], "key": True, "key_page": "https://aistudio.google.com/apikey"},
    "claude": {"name": "Claude", "kind": "anthropic", "url": "https://api.anthropic.com", "models": ["claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"], "key": True, "key_page": "https://platform.claude.com/settings/keys"},
    "other": {"name": "다른 곳 (OpenAI 형식) / Other (OpenAI-compatible)", "kind": "openai", "url": "", "models": [], "key": True, "key_page": ""},
}
IMAGES = {"deepseek-flash": True, "deepseek-v4-pro": False}
IMAGE_PREFIX = ("claude-", "muse-glimmer", "meta/muse-glimmer")

DEFAULTS = {
    "lang": "ko",
    "accepted": False,  # the first-run notice was read
    "provider": "deepseek",
    "url": "",  # empty = the address of the provider
    "model": "deepseek-flash",
    "effort": "low",  # off | low | high : how much the model thinks before it answers
    "images": "ask",  # off | ask (only when the model wants to look) | always
    "sees": None,  # the model accepts images: True / False, None = use what is known about it
    "player": {"on": True, "provider": "deepseek", "url": "", "model": "deepseek-flash"},  # the quick model that presses; the one above leads
    "prices": {},  # "provider/model": [input, cached input, output] in USD per 1M tokens, written by the user
    "max_steps": 40,  # questions to the model for one request
    "max_cost": 0.10,  # USD for one request; you are asked before it goes on
    "max_tokens": 1000000,  # the limit used when the price is not known, and for local models
    "context": 32000,  # tokens a local model has room for
    "block": [],  # more sites that may never be opened
    "allow": [],  # sites taken off the block list by the user
    "voice": "off",  # off | windows (Win+H) | api
    "voice_url": "",
    "voice_model": "",
    "log": False,
}


HAND_URL = "http://127.0.0.1:8081"
WAYS = {  # ready-made combinations for the settings page and the command line
    "hand": {"provider": "local", "url": "http://127.0.0.1:8080", "model": "muse-glimmer-1.5", "player": {"on": True, "provider": "local", "url": HAND_URL, "model": "deepdive-hand"}},
    "deep": {"provider": "deepseek", "url": "", "model": "deepseek-flash", "player": {"on": True, "provider": "deepseek", "url": "", "model": "deepseek-flash"}},
    "one": {"player": {"on": False}},
}


def load() -> dict:
    out = copy.deepcopy(DEFAULTS)
    try:
        got = json.loads((HOME / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    merge(out, got)
    return out


def merge(s: dict, new: dict) -> None:
    """Takes over only known names with the right kind of value."""
    kinds = {"lang": ("ko", "en"), "effort": ("off", "low", "high"), "images": ("off", "ask", "always"), "voice": ("off", "windows", "api"), "provider": tuple(PROVIDERS)}
    for k, v in (new or {}).items():
        if k not in DEFAULTS:
            continue
        if k in kinds:
            if v in kinds[k]:
                s[k] = v
        elif k == "sees":
            if v in (True, False, None):
                s[k] = v
        elif k == "player":
            if isinstance(v, dict):
                for a, b in v.items():
                    if a == "on":
                        s[k][a] = bool(b)
                    elif a == "provider" and b in PROVIDERS or a in ("url", "model") and isinstance(b, str):
                        s[k][a] = b.strip()
        elif k == "prices":
            if isinstance(v, dict):
                s[k] = {str(a): [max(0.0, float(x)) for x in b] for a, b in v.items() if isinstance(b, (list, tuple)) and len(b) == 3}
        elif k in ("block", "allow"):
            if isinstance(v, list):
                s[k] = [str(x).strip().lower() for x in v if str(x).strip()][:500]
        elif isinstance(DEFAULTS[k], bool):
            s[k] = bool(v)
        elif isinstance(DEFAULTS[k], (int, float)):
            low, high = {"max_steps": (1, 200), "max_cost": (0.001, 100), "max_tokens": (1000, 10 ** 9), "context": (8000, 2 * 10 ** 6)}[k]
            s[k] = type(DEFAULTS[k])(min(high, max(low, float(v))))
        else:
            s[k] = str(v).strip()


def save(s: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    t = HOME / "settings.tmp"
    t.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(t, HOME / "settings.json")


def sees(s: dict, provider: str = "", model: str = "") -> bool:
    """Does the chosen model take pictures? What the user set (or the connection test found) comes first."""
    m = (model or s["model"]).lower()
    if not model and s["sees"] is not None:
        return bool(s["sees"])
    return IMAGES.get(m, m.startswith(IMAGE_PREFIX))
