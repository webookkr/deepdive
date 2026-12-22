"""빠른 실행 경로 (Freefall 안 거침).
말(글자) → gemma가 짧은 계획(JSON) → 워크스테이션 UI-Venus가 누를 위치(0.4초) → 도우미가 직접 실행.
- 크롬 탭: 화면 요소(UI Automation)로 그 탭을 직접 선택 (크롬이 보낸 클릭 신호를 무시해서. 측정)
- 페이지 안: 페이지 위젯에 클릭·글자 신호를 바로 보냄 (가려져 있어도 됨. 측정)
처리 못 하는 말(질문·세기 등)은 False를 돌려 기존 경로로 넘긴다."""

from __future__ import annotations

import base64
import io
import json
import re
import threading
import time
import ctypes
import ctypes.wintypes as wt

import requests

import look
import omni

import os
# 밖(일반 PC)에서는 중계기를 거침: QDIVE_RELAY 가 있으면 https://<그 주소>/ground/v1/chat/completions
_relay = os.environ.get("QDIVE_RELAY", "")
GROUND_URL = (_relay.replace("wss://", "https://").rsplit("/live", 1)[0] + "/ground/v1/chat/completions") if _relay \
    else "https://<home-server>.<tailnet>:8446/v1/chat/completions"
GEMMA_URL = "https://<home-server>.<tailnet>:8443/v1/chat/completions"
EDGE = 1280  # 1280px q80 이 가장 정확(4/4)하고 빠름. 1834는 3/4, 1024는 2/4 (측정)
S = requests.Session()
if os.environ.get("QDIVE_KEY"):
    S.headers["x-qdive-key"] = os.environ["QDIVE_KEY"]  # 중계기 열쇠
# 연결 재사용: 매번 새로 열면 9~13초, 재사용하면 0.4초 (측정)
u32 = ctypes.windll.user32

PLAN = (
    "사용자가 Windows 앱({app})에 말로 지시했다. 화면을 누르거나 글자를 넣는 지시면 JSON 한 줄로만 답해라:\n"
    '{{"steps":[{{"do":"click","target":"영어로 쓴 누를 대상과 위치 설명"}},{{"do":"type","text":"넣을 글"}},{{"do":"key","name":"enter"}}]}}\n'
    "target 예: \"the '웃음·연재' tab in the left vertical tab list\", \"the board search box\", \"the first post title in the list\".\n"
    "질문·세기·요약·스크롤·창 띄우기처럼 누르기/입력이 아니면 {{\"steps\":[]}}.\n"
    "지시: {text}"
)


TYPE_RE = re.compile(r"^(.*?)(?:에다가?|에)\s+(.+?)\s*(?:라고\s*)?(?:입력|써|쳐|적어)")
CLICK_RE = re.compile(r"클릭|눌러|누르|선택|들어가")
QUESTION_RE = re.compile(r"몇|뭐|무엇|어떤|알려|\?|세어|요약|읽어")


def quick_plan(text: str) -> list[dict] | None:
    """흔한 말은 규칙으로 바로 (gemma 안 거침, 0초). 모르면 None."""
    t = re.sub(r"^(크롬|메모장)\s*(에서|창에서)?\s*", "", text.strip())
    if QUESTION_RE.search(t):
        return []
    m = TYPE_RE.search(t)
    if m:
        return [{"do": "click", "target": m.group(1)}, {"do": "type", "text": m.group(2).strip(" \"'")}]
    if CLICK_RE.search(t):
        target = text.strip()
        if "탭" in t:  # "클로드 탭"만 주면 즐겨찾기 줄을 짚음 (측정)
            target += " (a browser tab in the tab list, not a bookmark)"
        return [{"do": "click", "target": target}]
    return None


def plan(text: str, app: str) -> list[dict]:
    q = quick_plan(text)
    if q is not None:
        return q
    r = S.post(GEMMA_URL, json={
        "model": "qwen3omni", "temperature": 0, "max_tokens": 120,
        "messages": [{"role": "user", "content": PLAN.format(app=app, text=text)}]}, timeout=15)
    if r.status_code != 200:
        return []
    out = r.json()["choices"][0]["message"]["content"] or ""
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        return []
    try:
        return list(json.loads(m.group(0)).get("steps") or [])
    except ValueError:
        return []


def warmup() -> None:
    """재시작 뒤 첫 요청은 3초 넘게 걸림 (CUDA 준비). 도우미 시작 때 한 번 미리 보냄."""
    from PIL import Image
    try:
        locate(Image.new("RGB", (320, 200), "white"), "the center")
    except Exception:  # noqa: BLE001
        pass


def _tab_box(top: int, r) -> tuple[int, int, int, int] | None:
    """화면 요소로 읽은 탭들이 차지한 영역 (창 이미지 좌표). 모르면 None."""
    c = _tabs.get(top)
    if not c or not c[1]:
        return None
    w, h = r.right - r.left, r.bottom - r.top
    x0 = max(0, min(t[0] for t in c[1]) - r.left - 10)
    x1 = min(w, max(t[2] for t in c[1]) - r.left + 10)
    y0 = max(0, min(t[1] for t in c[1]) - r.top - 10)
    y1 = min(h, max(t[3] for t in c[1]) - r.top + 10)
    if x1 - x0 < 40 or y1 - y0 < 20:
        return None
    return x0, y0, x1, y1


def _tab_hint(top: int) -> str:
    """탭이 세로 목록인지 가로 줄인지 화면 요소로 보고 위치 설명을 붙인다 ('왼쪽 세로 탭 목록'이라 하면 매번 맞음: 측정)."""
    c = _tabs.get(top)
    if c and len(c[1]) >= 2:
        xs = {t[0] for t in c[1]}
        if len(xs) <= 2:  # 왼쪽 x가 다 같음 = 세로 목록
            return " (a tab in the vertical tab list on the left side of the window, not a bookmark)"
        return " (a tab in the tab strip at the very top of the window, not a bookmark)"
    return " (a browser tab, not a bookmark)"


def locate(img, target: str, shrink: bool = True) -> tuple[int, int] | None:
    im = img.copy()
    if shrink:
        im.thumbnail((EDGE, EDGE))
    b = io.BytesIO()
    im.convert("RGB").save(b, "JPEG", quality=80)
    r = S.post(GROUND_URL, json={
        "model": "ground", "temperature": 0, "max_tokens": 30,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()}},
            {"type": "text", "text": f"Locate the UI element for: {target}\nAnswer with the center point as (x, y) on a 0-1000 scale."}]}]},
        timeout=15)
    out = r.json()["choices"][0]["message"]["content"] or ""
    m = re.search(r"(\d+)\s*,\s*(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


# ---- 크롬 탭 (화면 요소). 화면 요소 작업은 계속 살아 있는 전용 스레드 하나에서만
# (다른 스레드에서 만든 요소를 쓰거나 버리면 프로그램이 죽음: 측정) ----
import queue as _queue

_tabs: dict[int, tuple[float, list]] = {}
_jobs: _queue.Queue = _queue.Queue()


def _uia_worker():
    import uiautomation as auto
    auto.UIAutomationInitializerInThread().__enter__()  # 끝내지 않음 (프로그램 끝까지 유지)
    while True:
        fn, args, done = _jobs.get()
        try:
            done.append(fn(auto, *args))
        except Exception as e:  # noqa: BLE001
            done.append(e)


threading.Thread(target=_uia_worker, daemon=True).start()


def _run(fn, *args, wait: float | None = 10):
    done: list = []
    _jobs.put((fn, args, done))
    if wait is None:
        return None
    end = time.time() + wait
    while not done and time.time() < end:
        time.sleep(0.01)
    r = done[0] if done else None
    return None if isinstance(r, Exception) else r


def _read_tabs(auto, top: int):
    w = auto.ControlFromHandle(top)
    out = []
    for c, _ in auto.WalkControl(w, maxDepth=25):
        if c.ControlTypeName == "TabItemControl":
            b = c.BoundingRectangle
            out.append((b.left, b.top, b.right, b.bottom, c.Name, c))
    _tabs[top] = (time.time(), out)
    return len(out)


def warm_tabs(top: int) -> None:
    _run(_read_tabs, top, wait=None)


def _select(auto, top: int, sx: int, sy: int):
    cached = _tabs.get(top)
    if not cached:
        return None
    hit = [t for t in cached[1] if t[0] <= sx < t[2] and t[1] <= sy < t[3]]
    if not hit:
        return None
    c = hit[0][5]
    p = c.GetPattern(auto.PatternId.SelectionItemPattern)
    if p:
        p.Select()
    else:
        c.GetPattern(auto.PatternId.InvokePattern).Invoke()
    return hit[0][4]


def _select_tab(top: int, sx: int, sy: int) -> str | None:
    """그 점이 탭 위면 그 탭을 직접 선택하고 이름을 돌려준다."""
    return _run(_select, top, sx, sy, wait=3)


def keep_fresh(top: int, max_age: float = 15) -> None:
    """탭 목록이 오래됐으면 뒤에서 다시 읽는다 (지금 지시는 기다리지 않음)."""
    c = _tabs.get(top)
    if not c or time.time() - c[0] > max_age:
        warm_tabs(top)


TAB_COUNT_RE = re.compile(r"탭.*(몇|개수)|(몇|개수).*탭")


def tab_count(top: int) -> int | None:
    """'탭 몇 개야' - 사진으로는 못 셈(10개·18개로 틀림), 화면 요소로 정확히 셈."""
    return _run(_read_tabs, top, wait=8)


def act(text: str, app: str, top: int, log=print) -> bool:
    """처리했으면 True. 누르기/입력이 아니면 False (기존 경로로)."""
    t0 = time.time()
    steps = plan(text, app)
    t_plan = time.time() - t0
    if not steps:
        return False
    img = None
    r = wt.RECT()
    u32.GetWindowRect(top, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    for st in steps:
        do = st.get("do")
        if do == "click":
            if img is None:
                img = look.window_image(top)
            t1 = time.time()
            target = st.get("target", text)
            if app == "chrome" and "탭" in target:
                target = target.replace(" (a browser tab in the tab list, not a bookmark)", "") + _tab_hint(top)
            # 탭 목록만 잘라 보내기(_tab_box)는 이 화면에서 한 줄 어긋나고 빠르지도 않아 끔 (측정)
            box = None
            if box:  # 탭 목록 부분만 원래 크기로 잘라 보냄: 0.66 → 0.41초, 정확도 같거나 나음 (측정)
                x0, y0, x1, y1 = box
                pt = locate(img.crop(box), target, shrink=False)
                if pt:
                    sx = r.left + x0 + int(pt[0] / 1000 * (x1 - x0))
                    sy = r.top + y0 + int(pt[1] / 1000 * (y1 - y0))
                    pt = (int((sx - r.left) / w * 1000), int((sy - r.top) / h * 1000))
            else:
                pt = locate(img, target)
                if pt:
                    sx, sy = r.left + int(pt[0] / 1000 * w), r.top + int(pt[1] / 1000 * h)
            if not pt:
                log("  위치를 못 찾음:", target)
                return True
            t_loc = time.time() - t1
            tab = _select_tab(top, sx, sy) if app == "chrome" else None
            if tab:  # 탭을 골라도 탭 위치는 그대로라 목록을 다시 읽지 않음 (다시 읽기 3초가 다음 지시를 막았음)
                log(f"  ▶ 탭 선택: {tab}  (계획 {t_plan:.2f}s, 위치 {t_loc:.2f}s, 선택 {time.time() - t1 - t_loc:.2f}s)")
                img = None
            else:
                omni.execute([f"click {pt[0]} {pt[1]}"], top)
                log(f"  ▶ 클릭 {st.get('target')} → {pt}  (계획 {t_plan:.2f}s, 위치 {time.time() - t1:.2f}s)")
        elif do == "type":
            omni.execute([f'type "{st.get("text", "")}"'], top)
            log(f"  ▶ 입력: {st.get('text')}")
        elif do == "key":
            omni.execute([f"key {st.get('name', '')}"], top)
            log(f"  ▶ 키: {st.get('name')}")
        time.sleep(0.1)
    log(f"  (전체 {time.time() - t0:.2f}s)")
    return True
