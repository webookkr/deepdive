"""손 모델 시험: qdive2 기록(traces)의 'act' 장면마다 손 모델에게 같은 질문을 다시 던져,
그때 Qwen4(빠른 모드)가 고른 행동과 얼마나 같은지, 얼마나 빠른지 잰다.

사용:
  python eval_hand.py --url http://HOST:8450/v1 --model hand            # 작은 손 모델
  python eval_hand.py --model qwen4-35b-a3b-balanced                     # 기준(두뇌 서버, 같은 조건)
결과는 traces/eval_<model>.jsonl 에도 남는다 (나중에 학습 자료로 쓰기 쉽게).
"""
from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import statistics
import sys
import time

sys.path.insert(0, "D:/freefall/ptt")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import requests  # noqa: E402

import fast_click as fc  # noqa: E402
import hand_line as hl  # noqa: E402
from qdive2 import HAND_SUBGOAL  # noqa: E402
from run_motor import planner_url  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def norm(d: dict) -> tuple[str, str]:
    act = (d.get("action") or "").lower()
    if act == "key":
        return act, (d.get("key") or "").lower().replace(" ", "")
    if act in ("click", "double_click", "right_click"):
        return "click", ""
    return act, ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="")
    ap.add_argument("--model", default="hand")
    ap.add_argument("--app", default="Vampire Crawlers")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--line", action="store_true", help="작은 손용 한 줄 답 형식")
    args = ap.parse_args()
    url = args.url or planner_url()
    g, sk = fc.load_guide(args.app), fc.load_skill(args.app)
    system = hl.build_hand_system(g, sk) if args.line else fc.build_system(g, sk)
    sess = requests.Session()

    cases = []
    for tf in sorted(glob.glob(os.path.join(HERE, "traces", "2*", "trace.jsonl"))):
        goal = ""
        for line in open(tf, encoding="utf-8"):
            r = json.loads(line)
            if r["kind"] == "start":
                goal = r["goal"]
            elif r["kind"] == "hand_act" and r.get("img"):
                cases.append((os.path.join(os.path.dirname(tf), r["img"]), goal, r["sub"], r["action"], r.get("locked")))
    if args.limit:
        cases = cases[: args.limit]
    print(f"{len(cases)} 장면, 모델 {args.model} @ {url}")

    out = open(os.path.join(HERE, "traces", f"eval_{args.model.replace('/', '_')}{'_line' if args.line else ''}.jsonl"), "w", encoding="utf-8")
    same_type = same_full = errors = 0
    ms = []
    for i, (img, goal, sub, ref, locked) in enumerate(cases):
        b64 = base64.b64encode(open(img, "rb").read()).decode()
        t = time.time()
        try:
            if args.line:
                d = hl.ask_hand(sess, url, args.model, system, goal, sub, b64, [], keys_only=bool(locked))
            else:
                d = fc.ask_planner(sess, url, args.model, goal + HAND_SUBGOAL.format(sub=sub), b64, [],
                                   keys_only=bool(locked), system=system)
        except Exception as e:  # noqa: BLE001
            errors += 1
            print(f"  #{i} 오류 {e}")
            continue
        dt = (time.time() - t) * 1000
        ms.append(dt)
        a, b = norm(ref), norm(d)
        same_type += a[0] == b[0]
        same_full += a == b
        out.write(json.dumps({"img": img, "sub": sub, "ref": ref, "got": d, "ms": int(dt)}, ensure_ascii=False) + "\n")
        if i % 20 == 0:
            print(f"  #{i} {dt:.0f}ms 기준={a} 손={b}")
    n = len(ms)
    if n:
        print(f"\n결과 {args.model}: {n}장면  행동종류 일치 {same_type / n:.0%}  완전 일치 {same_full / n:.0%}  "
              f"오류 {errors}  지연 중앙값 {statistics.median(ms):.0f}ms  p90 {sorted(ms)[int(n * 0.9) - 1]:.0f}ms")


if __name__ == "__main__":
    main()
