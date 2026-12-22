"""Enter → 첫 동작 줄까지 시간 측정 (두뇌만, 실행 없음). 딥다이브 '미리 생각' 설계 검증용.

방식:
  now      지금: 새 화면 + 전체 지시, 생각 low
  warm     화면을 미리 읽혀 둠(쓰는 동안 미리 넣기) → Enter 때는 글만, 생각 low
  nothink  새 화면 + 답 앞부분 미리 채움(생각 건너뛰기)
  warm_nothink  둘 다 (미리 생각이 빗나간 경우의 시간)
  spec_hit 쓰다 멈춘 순간 미리 생각을 끝내 둠 → Enter 뒤 남은 시간 = 0 (미리 생각에 걸린 시간만 기록)

쓰는 법: python ttfa.py [--reps 1] [--out runs/ttfa_<날짜>.jsonl]
두뇌 주소는 motor/run_motor.planner_url() (집 서버). 슬롯 하나(-np 1)라 순서대로만 보낸다.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import sys
import time

import requests
from PIL import ImageDraw, ImageGrab

sys.path.insert(0, "D:/freefall/motor")
from run_motor import planner_url  # noqa: E402

SYSTEM = ("You control a Windows PC for the user. Look at the screen and reply ONLY with action lines, one per line:\n"
          "- open <app or url>\n- type <text>\n- key <combo>\n- click <what to click>\n- say <answer to the user>\n- done\n"
          "Every line starts with '- '. No explanations.")
TASKS = [
    "메모장 열고 '회의는 3시'라고 써 줘",
    "크롬에서 위키백과 대한민국 문서 열어 줘",
    "계산기로 1234 곱하기 5678 계산해 줘",
    "D:\\freefall\\desk\\in 폴더 열어 줘",
    "지금 맨 앞에 있는 창 제목이 뭐야?",
]
MODES = ("now", "warm", "nothink", "warm_nothink", "spec_hit")


def shot_b64(tag: int) -> str:
    im = ImageGrab.grab(bbox=(0, 0, 1920, 1080), all_screens=True).resize((1280, 720))
    d = ImageDraw.Draw(im)  # 매번 다른 그림 (캐시가 안 맞게): 구석 점 하나
    random.seed(tag)
    d.rectangle((0, 0, 3, 3), fill=(random.randrange(256), random.randrange(256), random.randrange(256)))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=70)
    return base64.b64encode(b.getvalue()).decode()


def msgs(img: str, text: str):
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}},
                                         {"type": "text", "text": text}]}]


# 생각(to=self) 없이 바로 답부터. 빈 글이면 모델이 곧바로 끝내므로(측정) 줄 머리 '-' 하나를 미리 채움
PREFILL = [{"role": "assistant", "content": "-", "recipient": "user"}]


def call(url, messages, max_tokens=200, stream=True):
    """(첫 동작 줄 초, 전체 초, 내용, 생각 글자 수, timings)."""
    t0 = time.time()
    body = {"model": "m", "messages": messages, "reasoning_effort": "low", "max_tokens": max_tokens, "temperature": 0,
            "cache_prompt": True, "id_slot": 0, "stream": stream}
    first, content, reasoning, tm = None, "", 0, {}
    with requests.post(url, json=body, timeout=300, stream=stream) as r:
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        if not stream:
            d = r.json()
            return None, time.time() - t0, d["choices"][0]["message"].get("content") or "", 0, d.get("timings", {})
        for raw in r.iter_lines():
            if not raw.startswith(b"data: ") or raw == b"data: [DONE]":
                continue
            d = json.loads(raw[6:])
            if d.get("timings"):
                tm = d["timings"]
            for ch in d.get("choices") or []:
                de = ch.get("delta") or {}
                reasoning += len(de.get("reasoning_content") or "")
                content += de.get("content") or ""
                if first is None and "\n" in content.strip():
                    first = time.time() - t0
    total = time.time() - t0
    return (first or total), total, content.strip(), reasoning, tm


def warm(url, img, partial):
    """쓰는 동안 미리 넣기: 화면 + 지금까지 쓴 글을 읽혀만 둔다 (출력 1토큰)."""
    t = time.time()
    call(url, msgs(img, partial), max_tokens=1, stream=False)
    return time.time() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs",
                                                  time.strftime("ttfa_%Y%m%d_%H%M.jsonl")))
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    url = planner_url().rstrip("/") + "/chat/completions"
    tag = int(time.time())
    rows = []
    for _rep in range(a.reps):
        for task in TASKS:
            partial = task[: max(4, len(task) * 2 // 3)]  # 쓰다 멈춘 지점 (글의 2/3)
            for mode in MODES:
                tag += 1
                img = shot_b64(tag)
                pre = 0.0
                if mode in ("warm", "warm_nothink"):
                    pre = warm(url, img, partial)
                if mode == "spec_hit":
                    # 손이 멈춘 순간(글이 다 쓰인 뒤 Enter 직전) 미리 생각 → Enter 뒤 기다림 0
                    _, tot, out, rs, tm = call(url, msgs(img, task) + PREFILL)
                    row = dict(task=task, mode=mode, first_act_s=0.0, total_s=0.0, before_enter_s=round(tot, 2),
                               reasoning_chars=rs, out=out, prompt_n=tm.get("prompt_n"))
                else:
                    m = msgs(img, task) + (PREFILL if "nothink" in mode else [])
                    first, tot, out, rs, tm = call(url, m)
                    row = dict(task=task, mode=mode, first_act_s=round(first, 2), total_s=round(tot, 2),
                               before_enter_s=round(pre, 2), reasoning_chars=rs, out=out, prompt_n=tm.get("prompt_n"),
                               decode_tps=round(tm.get("predicted_per_second") or 0))
                rows.append(row)
                with open(a.out, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{mode:13s} 첫동작 {row['first_act_s']:5.2f}s 전체 {row['total_s']:5.2f}s 미리 {row['before_enter_s']:5.2f}s "
                      f"생각 {row['reasoning_chars']:4d}자 입력 {row['prompt_n']} | {task[:16]} → {row['out'][:70]!r}", flush=True)
    print("\n== 중간값 (Enter → 첫 동작) ==")
    for mode in MODES:
        v = sorted(r["first_act_s"] for r in rows if r["mode"] == mode)
        print(f"{mode:13s} {v[len(v) // 2]:.2f}s  (최소 {v[0]:.2f}, 최대 {v[-1]:.2f})")
    print("기록:", a.out)


if __name__ == "__main__":
    main()
