"""늘 듣기: 마이크 → 말 구간 감지(0.5초 쉬면 한 구절) → Whisper(워크스테이션, 안 되면 이 PC) → 글 큐.
fast_click 이 매 걸음 큐를 비워, 새 말이 오면 목표를 바로 바꾼다 ('멈춰' 류는 즉시 정지).
ptt.py 의 검증된 설정(소음 기준·잡음 거르기·지어낸 말 거르기)을 그대로 쓴다.
"""
from __future__ import annotations

import collections
import queue
import re
import threading
import time

import numpy as np
import sounddevice as sd

import ptt  # transcribe / looks_real / to_wav / 상수

STOP_WORDS = ("멈춰", "그만", "정지", "스톱", "중지", "멈추")


def is_stop(text: str) -> bool:
    t = re.sub(r"[^\w]", "", text)
    return any(w in t for w in STOP_WORDS) and len(t) <= 8


class Listener:
    def __init__(self, on_level=None, on_listening=None, on_text=None):
        self.texts: queue.Queue[str] = queue.Queue()
        self.on_text = on_text  # 선택: on_text(text, 말_끝난_시각, 받아쓰기_ms) — 지연 측정·즉시 반영용
        self.on_level = on_level
        self.on_listening = on_listening
        self._frames: queue.Queue = queue.Queue()
        self._segs: queue.Queue = queue.Queue()
        self.muted_until = 0.0  # 우리가 소리 낼 때 듣지 않기 (지금은 소리 안 냄)
        threading.Thread(target=self._vad, daemon=True).start()
        threading.Thread(target=self._stt, daemon=True).start()

    def _vad(self) -> None:
        stream = sd.InputStream(samplerate=ptt.RATE, channels=1, dtype="int16", blocksize=ptt.FRAME,
                                callback=lambda d, n, t, s: self._frames.put(d[:, 0].copy()))
        with stream:
            noise = [float(np.sqrt(np.mean(self._frames.get(timeout=3).astype(np.float32) ** 2))) for _ in range(33)]
            thr = max(400.0, float(np.median(noise)) * 3.5)
            print(f"[음성] 소음 {np.median(noise):.0f} -> 기준 {thr:.0f}. 말하면 바로 반영됩니다.")
            pre = collections.deque(maxlen=ptt.PREROLL)
            speech: list[np.ndarray] = []
            talking, loud, quiet = False, 0, 0
            while True:
                f = self._frames.get()
                if time.time() < self.muted_until:
                    pre.clear()
                    talking, speech = False, []
                    continue
                rms = float(np.sqrt(np.mean(f.astype(np.float32) ** 2)))
                if not talking:
                    pre.append(f)
                    loud = loud + 1 if rms > thr else 0
                    if loud >= 3:
                        talking, quiet, speech = True, 0, list(pre)
                        if self.on_listening:
                            self.on_listening()
                    continue
                speech.append(f)
                if self.on_level:
                    self.on_level(min(1.0, rms / (thr * 4)))
                quiet = quiet + 1 if rms < thr * 0.7 else 0
                dur = len(speech) * ptt.FRAME / ptt.RATE
                if quiet * ptt.FRAME / ptt.RATE >= ptt.SILENCE_END or dur >= ptt.MAX_SECONDS:
                    if dur - quiet * ptt.FRAME / ptt.RATE >= ptt.MIN_SECONDS:
                        self._segs.put((np.concatenate(speech), time.time()))
                    talking, loud, speech = False, 0, []
                    pre.clear()

    def _stt(self) -> None:
        while True:
            samples, t_end = self._segs.get()
            t0 = time.time()
            try:
                text = ptt.transcribe(ptt.to_wav(samples))
            except Exception as e:  # noqa: BLE001
                print(f"[음성] 받아쓰기 실패: {e}")
                continue
            if text and ptt.looks_real(text):
                if self.on_text:
                    self.on_text(text, t_end, (time.time() - t0) * 1000)
                else:
                    self.texts.put(text)

    def drain(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.texts.get_nowait())
            except queue.Empty:
                return out
