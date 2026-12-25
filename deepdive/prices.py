"""What a request costs. Prices in USD per 1M tokens, read from the official pages on 2026-12-25; they change, so check the pages.
  DeepSeek  https://api-docs.deepseek.com/quick_start/pricing
  Claude    https://platform.claude.com/docs/en/about-claude/pricing
Any other model: written in by the user, or "not known" (then only tokens are counted)."""
from __future__ import annotations

from datetime import datetime, timezone

CHECKED = "2026-12-25"
# (input, cached input, output). DeepSeek: these are the peak prices, everything else is half.
DEEPSEEK = {"deepseek-flash": (0.3, 0.006, 1.2), "deepseek-v4-pro": (1.32, 0.044, 3.96)}
# (input, cache read, output, cache write 5 min)
CLAUDE = {"claude-haiku-5-5": (0.10, 0.01, 0.50, 0.125), "claude-sonnet-5-6": (2, 0.10, 10, 2.5), "claude-opus-5-6": (4, 0.20, 20, 5), "claude-fable-5-2": (8, 0.20, 40, 10)}


def peak(now: datetime | None = None) -> bool:
    """DeepSeek's peak hours: 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday.
    Chinese public holidays are off-peak too, but are not known here: on those days the shown cost is too high, never too low."""
    t = now or datetime.now(timezone.utc)
    return t.weekday() < 5 and (1 <= t.hour < 4 or 6 <= t.hour < 10)


def of(provider: str, model: str, mine: dict | None = None, now: datetime | None = None, prompt: int = 0):
    """(input, cached, output, cache write) or None when the price is not known."""
    if m := (mine or {}).get(f"{provider}/{model}"):
        return (m[0], m[1], m[2], m[0])
    if provider == "local":
        return (0, 0, 0, 0)
    if provider == "deepseek" and model in DEEPSEEK:
        k = 1 if peak(now) else 0.5
        a, b, c = (x * k for x in DEEPSEEK[model])
        return (a, b, c, a)
    if provider == "claude" and model in CLAUDE:
        k = 5 if model == "claude-haiku-5-5" and prompt > 100_000 else 1  # Haiku 5.5: five times as much for prompts over 100,000 tokens
        return tuple(x * k for x in CLAUDE[model])
    return None


class Meter:
    """Tokens and cost of one request."""

    def __init__(self, mine: dict | None = None):
        self.mine, self.calls, self.input, self.cached, self.output, self.usd, self.unknown = mine or {}, 0, 0, 0, 0, 0.0, False

    def add(self, provider: str, model: str, u: dict, now: datetime | None = None) -> float:
        """u: input (all of it), cached, written, output, and usd when the service told the cost itself."""
        self.calls += 1
        self.input += u["input"]
        self.cached += u["cached"]
        self.output += u["output"]
        p = of(provider, model, self.mine, now, u["input"])
        if u.get("usd") is not None:
            c = float(u["usd"])
        elif p is None:
            self.unknown, c = True, 0.0
        else:
            fresh = max(0, u["input"] - u["cached"] - u.get("written", 0))
            c = (fresh * p[0] + u["cached"] * p[1] + u.get("written", 0) * p[3] + u["output"] * p[2]) / 1e6
        self.usd += c
        return c

    @property
    def tokens(self) -> int:
        return self.input + self.output

    def view(self) -> dict:
        return {"calls": self.calls, "input": self.input, "cached": self.cached, "output": self.output, "usd": round(self.usd, 6), "unknown": self.unknown}
