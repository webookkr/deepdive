"""판이 끝날 때(죽음·시간 끝) 두뇌(Qwen4, 생각 켬)가 왜 졌는지 돌아보고 '전략 교훈' 파일을 고쳐 쓴다.

스킬 파일(skills/<app>.md)은 조작 요령, 이 파일(skills/<app>_strategy.md)은 이기는 법(덱·체력·길·마을 돈 쓰기).
다음 판부터 두뇌 시스템 글에 들어가 판단을 바꾼다.
"""
from __future__ import annotations

import os
import re
import time

import fast_click as fc


def strategy_path(app: str) -> str:
    return fc.skill_path(app)[:-3] + "_strategy.md"


def load_strategy(app: str) -> str:
    p = strategy_path(app)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def reflect(sess, url, model, app: str, goal: str, history: list[str], outcome: str) -> str | None:
    """history: 두뇌가 본 상황 요약들 (시간순). outcome: 'died' / 'timeout' 등."""
    old = load_strategy(app)
    prompt = (
        f"You are the strategist for an agent that plays '{app}'. A run just ended: {outcome}.\n"
        f"Goal: {goal}\n\n"
        "Current strategy lessons file:\n---\n" + (old or "(empty)") + "\n---\n\n"
        "What the agent saw during this run, in time order (situation summaries with HP, floor, gold, hand, rewards):\n"
        + "\n".join(history[-120:]) + "\n\n"
        "Think about WHY the run was lost or stalled: where HP was lost (which floor, which fight), which rewards "
        "were picked, whether healing was used well, whether fights could have been skipped, how village gold "
        "was spent, and where time was wasted. Then rewrite the strategy file in English markdown, max 18 bullet "
        "lines under headings (## Deck & rewards, ## HP & routing, ## Bosses, ## Village spending). Keep old lines "
        "that are still supported, drop ones this run contradicts. Each line must be a concrete rule the planner can "
        "apply on screen (e.g. 'below 50% HP, skip skull tiles and go chest -> exit'). No key-press mechanics "
        "(another file covers controls). Output only the file content.")
    body = {"model": model, "temperature": 0.3, "max_tokens": 6000,
            "chat_template_kwargs": {"enable_thinking": True},
            "messages": [{"role": "user", "content": prompt}]}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=300)
    r.raise_for_status()
    text = (r.json()["choices"][0]["message"]["content"] or "").strip()
    text = re.sub(r"(?s)^.*</think>", "", text).strip()
    text = re.sub(r"^```\w*\n|\n```$", "", text).strip()
    if len(text) < 60:
        return None
    p = strategy_path(app)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if os.path.exists(p):
        os.replace(p, p + f".{int(time.time())}.bak")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return p
