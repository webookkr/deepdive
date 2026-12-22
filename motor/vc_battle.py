"""Vampire Crawlers card battle with combos.

Game rule (Epic Games Store guide): playing cards in ASCENDING mana cost builds a combo
that multiplies their effect by the streak length.  Measured 2026-12-20 on this PC:
- in battle only the keyboard works (mouse hover/click on cards and the sort button do nothing);
- a/d move the highlighted card and WRAP around; enter plays it;
- after a card is played the highlight moves to its LEFT neighbour;
- '자동 턴 종료' is on, so the turn ends by itself when nothing more can be played.
Per turn, Qwen4 reads the hand once (costs left->right + which card is raised, ~1.5-2 s),
then code plays the cards cheapest first with exact a/d presses.
"""
from __future__ import annotations

import base64
import io
import json
import re

HAND_BOX = (380, 560, 1560, 1080)   # full-res 1920x1080 crop that holds the hand
PROMPT = ("This is the hand of cards in a card battle. List every card from LEFT to RIGHT. "
          "Each card shows its mana cost as a number in a blue circle at its top-left corner. "
          "One card is raised higher than the others (it is selected). "
          'Answer only JSON: {"costs": [numbers left to right], "names": [card names], '
          '"raised": index of the raised card (0-based)}. If no cards are visible answer {"costs": []}.')


def read_hand(sess, url: str, model: str, full_img) -> dict:
    """{'costs': [...], 'names': [...], 'raised': i} from a 1920x1080 screenshot."""
    img = full_img if full_img.size == (1920, 1080) else full_img.resize((1920, 1080))
    b = io.BytesIO()
    img.crop(HAND_BOX).convert("RGB").save(b, "JPEG", quality=85)
    body = {"model": model, "temperature": 0, "max_tokens": 220,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()}},
                {"type": "text", "text": PROMPT}]}],
            "chat_template_kwargs": {"enable_thinking": False}}
    r = sess.post(url.rstrip("/") + "/chat/completions", json=body, timeout=30).json()
    txt = r["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", txt, re.S)
    d = json.loads(m.group(0)) if m else {}
    costs = [int(c) if str(c).lstrip("-").isdigit() else 9 for c in (d.get("costs") or [])][:12]
    raised = d.get("raised")
    if not isinstance(raised, int) or not (0 <= raised < len(costs)):
        raised = len(costs) - 1
    return {"costs": costs, "names": (d.get("names") or [])[:12], "raised": raised}


def moves(cur: int, target: int, n: int) -> list[str]:
    """Shortest a/d presses from cur to target in a wrapping row of n cards."""
    if n <= 1 or cur == target:
        return []
    right = (target - cur) % n
    left = (cur - target) % n
    return ["d"] * right if right < left else ["a"] * left


def play_turn(hand: dict, press, played_ok, log=print) -> tuple[int, list[int]]:
    """Play the hand cheapest-first. press(key) presses a key; played_ok() says whether the
    last enter actually played a card. Returns (cards played, costs left unplayed)."""
    row = list(enumerate(hand["costs"]))            # (original slot, cost), left->right
    cur = hand["raised"]
    played, skipped = 0, set()
    while row:
        cand = sorted((c for c in row if c[0] not in skipped), key=lambda c: (c[1], row.index(c)))
        if not cand:
            break
        target = row.index(cand[0])
        for k in moves(cur, target, len(row)):
            press(k)
        cur = target
        press("enter")
        if played_ok():
            log(f"      카드 냄: 비용 {cand[0][1]} (자리 {target}/{len(row)})")
            row.pop(target)
            played += 1
            cur = max(target - 1, 0)
        else:  # 마나 부족: 이보다 비싼 카드도 못 낸다
            for c in row:
                if c[1] >= cand[0][1]:
                    skipped.add(c[0])
    return played, [c[1] for c in row]
