"""훑어보기: 도우미가 직접 스크롤하고, 화면마다 gemma에게 '보이는 내용 옮겨 적기'만 시킨 뒤
모은 내용으로 답한다. Freefall 백그라운드 스크롤은 크롬이 무시하고(측정), 모델이 여러 화면을
기억하며 세는 것도 못 해서(측정) 이렇게 나눴다. 개수는 모델이 아니라 이 코드가 센다."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import io
import re
import time

import requests
from PIL import Image

GEMMA_URL = "https://<home-server>.<tailnet>:8443/v1/chat/completions"
GEMMA_MODEL = "qwen3omni"  # 2026-12-18 워크스테이션 GPU0이 gemma → Qwen3-Omni로 바뀜
MAX_SCREENS = 15
PAGE_NOTCHES = 4  # 한 번에 내릴 휠 칸 수 (7칸은 화면보다 많이 내려가 글을 건너뜀: 측정)

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetWindowDC.restype = wt.HDC
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


def window_image(hwnd: int) -> Image.Image:
    """다른 창에 가려져 있어도 창 내용을 찍는다 (PrintWindow, PW_RENDERFULLCONTENT)."""
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    hdc = user32.GetWindowDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mdc, bmp)
    user32.PrintWindow(hwnd, mdc, 2)
    bi = BITMAPINFOHEADER()
    bi.biSize, bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = ctypes.sizeof(bi), w, -h, 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(hwnd, hdc)
    return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)


def page_widget(top: int) -> tuple[int, wt.RECT] | None:
    """크롬 본문 위젯(가장 큰 Chrome_RenderWidgetHostHWND). 옆 패널은 제외."""
    kids = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum(h, _):
        if user32.IsWindowVisible(h):
            c = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, c, 128)
            if c.value in ("Chrome_RenderWidgetHostHWND", "Edit", "RichEditD2DPT", "RICHEDIT50W"):
                r = wt.RECT()
                user32.GetWindowRect(h, ctypes.byref(r))
                kids.append(((r.right - r.left) * (r.bottom - r.top), h, r))
        return True

    user32.EnumChildWindows(top, enum, 0)
    if not kids:
        return None
    _, h, r = max(kids, key=lambda k: k[0])
    return h, r


def capture_page(top: int) -> Image.Image:
    img = window_image(top)
    pw = page_widget(top)
    if pw:
        tr = wt.RECT()
        user32.GetWindowRect(top, ctypes.byref(tr))
        r = pw[1]
        img = img.crop((r.left - tr.left, r.top - tr.top, r.right - tr.left, r.bottom - tr.top))
    return img


def wheel(top: int, notches: int) -> None:
    """notches > 0 = 아래로."""
    pw = page_widget(top)
    if pw:
        target, r = pw
    else:
        target, r = top, wt.RECT()
        user32.GetWindowRect(top, ctypes.byref(r))
    x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    delta = -120 if notches > 0 else 120
    for _ in range(min(abs(notches), 300)):
        user32.PostMessageW(target, 0x020A, (delta & 0xFFFF) << 16, ((y & 0xFFFF) << 16) | (x & 0xFFFF))
        time.sleep(0.005)


def ask_gemma(prompt: str, img: Image.Image | None = None, max_tokens: int = 900) -> str:
    content: list = [{"type": "text", "text": prompt}]
    if img is not None:
        im = img.copy()
        im.thumbnail((1280, 1280))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=80)
        url = "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
        content.insert(0, {"type": "image_url", "image_url": {"url": url}})
    r = requests.post(GEMMA_URL, json={
        "model": GEMMA_MODEL, "temperature": 0, "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
    }, timeout=60)
    r.raise_for_status()
    return (r.json()["choices"][0]["message"]["content"] or "").strip()


EXTRACT = ("이 화면은 웹페이지의 일부다. 본문의 주된 목록에 있는 항목만 옮겨 적어라."
           " 게시판이면 글 목록 표(댓글 수·제목·글쓴이가 한 줄씩 있는 표)의 글 제목만 적는다."
           " 위쪽의 게시판 이름·카테고리 메뉴(예: 자유게시판 433, 학과 TALK), 사이드바, 광고, 버튼,"
           " 페이지 번호, 사이트 이름, 바닥글은 절대 적지 마라."
           " 화면에 보이는 순서대로 한 줄에 하나씩 원문 그대로 적고, 번호·기호·설명을 붙이지 마라."
           " 그런 목록이 화면에 없으면 '없음'만 써라.")


def _norm(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", s).lower()


def look(question: str, top: int, log=print) -> str:
    """맨 위부터 끝까지 내려가며 항목을 모으고 질문에 답한 문장을 돌려준다."""
    t0 = time.time()
    wheel(top, -300)  # 맨 위로
    time.sleep(0.6)
    seen: dict[str, str] = {}
    order: list[str] = []
    last_hash = ""
    for i in range(MAX_SCREENS):
        img = capture_page(top)
        hsh = hashlib.md5(img.resize((96, 96)).tobytes()).hexdigest()
        if hsh == last_hash:
            log(f"  (화면 {i}: 더 내려가지 않음 - 끝)")
            break
        last_hash = hsh
        lines = [l.strip(" -•*·\t") for l in ask_gemma(EXTRACT, img).splitlines()]
        new = 0
        for l in lines:
            k = _norm(l)
            if len(k) < 2 or l == "없음" or k in seen:
                continue
            seen[k] = l
            order.append(l)
            new += 1
        log(f"  화면 {i + 1}: 항목 {len(lines)}줄, 새로 {new}개 (누적 {len(order)}개)")
        wheel(top, PAGE_NOTCHES)
        time.sleep(0.5)
    took = time.time() - t0
    if re.search(r"몇 ?개|몇 ?건|세어|세 ?줘|개수", question):
        answer = f"모두 {len(order)}개입니다."
    else:
        listing = "\n".join(order[:200])
        answer = ask_gemma(f"아래는 한 웹페이지를 맨 위부터 끝까지 내려가며 옮겨 적은 항목들이다.\n{listing}\n\n"
                           f"질문: {question}\n한국어 두세 문장으로 답하라.", max_tokens=300)
    log(f"  ({len(order)}개 항목, {took:.1f}초)")
    return answer
