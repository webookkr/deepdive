"""Export hand-model training data from qdive2 traces (for LoRA of the small hand model on the server).

  python export_hand.py [--out D:/freefall/repo/evals/vc_hand] [trace dirs...]   (default: every trace with hand steps)

Per trace writes  <out>/<trace>.jsonl       steps that worked (screen changed as intended), plus a capped share of waits
                  <out>/<trace>.fail.jsonl  steps that did nothing / looped, for a teacher model to correct
and copies the frames the hand saw to <out>/frames/<trace>_<n>.jpg (640x360; the hand itself saw 1280x720).
Row: {"messages":[system, user[image,text], assistant], "images":[...], "meta":{...}}
Traces recorded before 2026-12-20 23:30 have no exact history/system: those are rebuilt and flagged in meta."""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hand_line as hl  # noqa: E402

NOTHING = 0.01   # under 1% screen change = the action did nothing
WAIT_SHARE = 0.10


def change(a: str, b: str) -> float:
    """Share of pixels that changed between two saved frames (160x90 grey)."""
    x = Image.open(a).convert("L").resize((160, 90))
    y = Image.open(b).convert("L").resize((160, 90))
    px, py = x.tobytes(), y.tobytes()
    return sum(1 for p, q in zip(px, py) if abs(p - q) > 25) / len(px)


def category(sub: str) -> str:
    s = sub.lower()
    if any(w in s for w in ("전투", "battle", "card", "카드", "턴")):
        return "battle"
    if any(w in s for w in ("보상", "reward", "고르", "선택", "보석", "상자", "chest", "event", "이벤트")):
        return "reward"
    if any(w in s for w in ("메뉴", "menu", "일시정지", "pause", "타이틀", "title", "마을", "지도")):
        return "menu"
    return "move"


def line_of(a: dict) -> str:
    return (a.get("_raw") or "").strip()


def hist_line(a: dict) -> str:
    act = (a.get("action") or "").lower()
    if act == "key":
        return f"key {a.get('key')}"
    if act in ("click", "double_click", "right_click", "drag"):
        return f"{act} '{a.get('target')}'"
    return act or "wait"


def export(tdir: str, out: str, fallback_sys: str) -> tuple[int, int]:
    recs = [json.loads(l) for l in open(os.path.join(tdir, "trace.jsonl"), encoding="utf-8")]
    start = next((r for r in recs if r.get("kind") == "start"), {})
    goal = start.get("goal", "")
    sys_path = os.path.join(tdir, "hand_system.txt")
    exact_sys = os.path.exists(sys_path)
    system = open(sys_path, encoding="utf-8").read() if exact_sys else fallback_sys
    name = os.path.basename(tdir.rstrip("/\\"))

    # group hand steps into the act-calls they came from (same sub-goal, not split by a finished step)
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for r in recs:
        if r.get("kind") == "step_done":
            if cur:
                groups.append(cur)
            cur = []
        elif r.get("kind") == "hand_act" and r.get("img") and line_of(r.get("action") or {}):
            if cur and cur[-1].get("sub") != r.get("sub"):
                groups.append(cur)
                cur = []
            cur.append(r)
    if cur:
        groups.append(cur)

    good, bad, waits = [], [], []
    for g in groups:
        rebuilt: list[str] = []
        for i, r in enumerate(g):
            a = r["action"]
            img = os.path.join(tdir, r["img"])
            hist = r.get("hist") if "hist" in r else rebuilt[-6:]
            nxt = os.path.join(tdir, g[i + 1]["img"]) if i + 1 < len(g) else None
            ch = change(img, nxt) if nxt else None
            act = (a.get("action") or "").lower()
            keys_only = r.get("keys_only", r.get("locked", False))
            text = (f"Overall goal: {goal}\nSub-goal (do only this): {r.get('sub', '')}\n"
                    f"Your last actions:\n{chr(10).join(hist) or '(none yet)'}" + (hl.KEYS_ONLY_LINE if keys_only else ""))
            row = {"messages": [{"role": "system", "content": system},
                                {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": text}]},
                                {"role": "assistant", "content": line_of(a)}],
                   "images": [f"frames/{name}_{r['n']:05d}.jpg"],
                   "meta": {"run": name, "n": r["n"], "category": category(r.get("sub", "")),
                            "change_after": None if ch is None else round(ch, 3),
                            "exact_prompt": "hist" in r and exact_sys}}
            if act in ("key", "click", "double_click", "right_click", "drag", "type"):
                if ch is None:
                    pass  # last step of the call: outcome unknown, skip
                elif ch >= NOTHING:
                    row["meta"]["ok"] = True
                    good.append((row, img))
                else:
                    row["meta"]["ok"] = False
                    row["meta"]["why"] = "nothing changed"
                    bad.append((row, img))
            elif act == "wait":
                row["meta"]["ok"] = True
                waits.append((row, img))
            elif act == "done":
                row["meta"]["ok"] = True
                good.append((row, img))
            rebuilt.append(hist_line(a) + ("" if ch is None else f" -> screen changed {ch:.0%}"
                                           + (" (NOTHING happened)" if ch < 0.01 else "")))
    good += waits[: int(len(good) * WAIT_SHARE)]

    os.makedirs(os.path.join(out, "frames"), exist_ok=True)
    for rows, suffix in ((good, ""), (bad, ".fail")):
        if not rows:
            continue
        with open(os.path.join(out, f"{name}{suffix}.jsonl"), "w", encoding="utf-8") as f:
            for row, img in rows:
                shutil.copyfile(img, os.path.join(out, row["images"][0]))
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(good), len(bad)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("traces", nargs="*")
    ap.add_argument("--out", default="D:/freefall/repo/evals/vc_hand")
    args = ap.parse_args()
    guide_p = os.path.join(HERE, "skills", "vampire_crawlers_guide.md")
    skill_p = os.path.join(HERE, "skills", "vampire_crawlers.md")
    fallback = hl.build_hand_system(open(guide_p, encoding="utf-8").read() if os.path.exists(guide_p) else "",
                                    open(skill_p, encoding="utf-8").read() if os.path.exists(skill_p) else "")
    dirs = args.traces or sorted(glob.glob(os.path.join(HERE, "traces", "*")))
    tg = tb = 0
    for d in dirs:
        if not os.path.exists(os.path.join(d, "trace.jsonl")):
            continue
        g, b = export(d, args.out, fallback)
        if g or b:
            print(f"{os.path.basename(d)}: ok {g}, fail {b}")
        tg, tb = tg + g, tb + b
    print(f"total ok {tg}, fail {tb} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
