"""딥다이브 학습용 기록: 동작 하나마다 '플레이어가 본 화면 + 감독 지시 + 플레이어 동작 + 결과 + 결과 화면'.

나중에 작은 플레이어를 학습시킬 교재 (2026-12-21). 한 판(목표)마다 폴더 하나:
    D:/freefall/traces/live/<YYYYmmdd_HHMMSS>/
        trace.jsonl            한 줄 = 동작 하나
        00001_pre.jpg          그 동작 직전에 모델이 본 화면 (중계기에 보낸 그 그림)
        00001_post.jpg         동작 뒤 처음 보낸 화면
jsonl 항목: i, t, goal, instruction(감독이 플레이어에게 준 마지막 지시), line(플레이어 동작 줄),
said(동작 설명), result, ok, frame{w,h,img_w,img_h,rect}, pre, post.
DEEPDIVE_TRACE=0 이면 끔.
"""

from __future__ import annotations

import json
import re
import os
import threading
import time

ROOT = os.environ.get("DEEPDIVE_TRACE_DIR", r"D:\freefall\traces\live")
ON = os.environ.get("DEEPDIVE_TRACE", "1") != "0"
SKIP = ("say", "confirm", "mark", "clear")  # 화면을 안 바꾸는 줄은 교재에서 뺌
_SECRET = re.compile(r"(?:비밀번호|암호|password|passwd|pw|pin|PIN)\s*[:=은는]?\s*([^\s,.)'\"]{3,})", re.I)


def secrets_in(*texts: str) -> set[str]:
    """지시·목표에 적힌 비밀번호류 값 (학습 기록에는 **** 로 가림)."""
    out = set()
    for t in texts:
        for m in _SECRET.finditer(t or ""):
            v = m.group(1)
            if v not in ("로", "를", "을"):
                out.add(v.rstrip("로를을"))
    return {v for v in out if len(v) >= 3}


def mask(text: str, secrets: set[str]) -> str:
    for v in secrets:
        text = text.replace(v, "****")
    return text


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.dir = None
        self.i = 0
        self.goal = ""
        self.instruction = ""
        self.frame = None  # (jpeg bytes, meta)
        self.waiting_post = []  # post 화면을 기다리는 항목 번호

    # ---- 감독 쪽 ----
    def start_goal(self, goal: str):
        if not ON:
            return
        with self.lock:
            self.goal, self.instruction, self.i, self.waiting_post = goal, "", 0, []
            self.dir = os.path.join(ROOT, time.strftime("%Y%m%d_%H%M%S"))
            os.makedirs(self.dir, exist_ok=True)

    def instruct(self, text: str):
        with self.lock:
            self.instruction = text

    # ---- 화면 ----
    def frame_sent(self, jpeg: bytes, meta: dict):
        if not ON:
            return
        with self.lock:
            self.frame = (jpeg, meta)
            if self.dir and self.waiting_post:
                for i in self.waiting_post:
                    self._write_img(f"{i:05d}_post.jpg", jpeg)
                self.waiting_post = []

    # ---- 플레이어 동작 ----
    def label(self, prev: str, prev_text: str):
        """중계기가 알려 준 이전 감독 지시의 결과(ok/redo)."""
        if not ON or not self.dir:
            return
        with self.lock, open(os.path.join(self.dir, "labels.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "prev": prev, "prev_text": prev_text},
                               ensure_ascii=False) + "\n")

    def plan(self, steps: list):
        """감독 체크리스트(단계·완료 조건·상태·증거). 판단마다 한 줄: 단계별 성공·재시도 학습 라벨."""
        if not ON or not self.dir:
            return
        with self.lock, open(os.path.join(self.dir, "plan.jsonl"), "a", encoding="utf-8") as f:
            sec = secrets_in(self.goal, self.instruction)
            line = json.dumps({"t": round(time.time(), 3), "steps": steps}, ensure_ascii=False)
            f.write(mask(line, sec) + "\n")

    def action(self, line: str, said: str, result: str, act: str = ""):
        if not ON or not line.strip():
            return
        head = line.split(None, 1)[0].lower()
        if head in SKIP:
            return
        with self.lock:
            if not self.dir:  # 목표 없이 받은 지시도 기록 (채팅 한 줄 지시)
                self.dir = os.path.join(ROOT, time.strftime("%Y%m%d_%H%M%S"))
                os.makedirs(self.dir, exist_ok=True)
            self.i += 1
            i = self.i
            pre = None
            meta = {}
            if self.frame:
                pre = f"{i:05d}_pre.jpg"
                self._write_img(pre, self.frame[0])
                meta = self.frame[1]
            r = str(result)
            sec = secrets_in(self.goal, self.instruction)
            rec = {"i": i, "t": round(time.time(), 3), "act": act, "goal": mask(self.goal, sec),
                   "instruction": mask(self.instruction, sec),
                   "line": mask(line, sec), "said": mask(said, sec), "result": mask(r[:2000], sec),
                   "ok": not (r.startswith("error") or r.startswith("refused")),
                   "frame": meta, "pre": pre, "post": f"{i:05d}_post.jpg"}
            with open(os.path.join(self.dir, "trace.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.waiting_post.append(i)

    def _write_img(self, name: str, jpeg: bytes):
        try:
            with open(os.path.join(self.dir, name), "wb") as f:
                f.write(jpeg)
        except OSError:
            pass


REC = Recorder()
