"""데스크 시험판 과제 20개: 지시문 + 자동 채점기. 기준 방식과 딥다이브가 같은 표를 쓴다.

부르는 곳: run_deepdive.py, run_baseline.py (둘 다 TASKS[n] 의 text 를 지시로 넣고, 끝나면 check(ctx) 로 채점).
ctx = {"said": 모델이 한 말 전부(str), "windows": 지금 보이는 창 {hwnd: (제목, 클래스, pid)}, "fg": 맨 앞 창 제목}
채점기는 (ok: bool, note: str) 를 돌려준다. 정답 숫자는 setup_desk.reset() 이 쓴 expected.json 에서 읽는다.
웹 정답(2·3·4번)은 채점 때 그 사이트에서 직접 가져온다 (사람 확인 없이 맞는지 보려고).
"""
from __future__ import annotations

import json
import os
import re

DESK = os.environ.get("DESK_DIR", r"D:\freefall\desk")
IN, OUT = os.path.join(DESK, "in"), os.path.join(DESK, "out")


def _exp() -> dict:
    with open(os.path.join(DESK, "expected.json"), encoding="utf-8") as f:
        return json.load(f)


def _nums(s: str) -> list[float]:
    return [float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*(?:\.\d+)?", s)]


def _hwp_text(path: str) -> tuple[str | None, list]:
    if not os.path.exists(path):
        return None, []
    import hwpread  # 한글을 띄우지 않고 파일을 바로 읽음 (보안 창이 안 뜸)

    d = hwpread.read(path)
    first = next((p for p in d["paras"] if p["text"].strip()), {})
    return d["text"], [d["tables"][0] if d["tables"] else [], first, d["paras"]]


def _read(path: str) -> str | None:
    if not os.path.exists(path):
        return None
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def _title(ctx, pattern: str) -> tuple[bool, str]:
    for t, _c, _p in ctx["windows"].values():
        if re.search(pattern, t):
            return True, "창: " + t[:60]
    return False, "창 없음"


# ---- 웹 정답 (채점 때 가져옴) ----
def _get(url: str) -> str:
    import requests

    return requests.get(url, timeout=15, headers={"User-Agent": "desk-eval/1.0"}).text


def _naver_econ_titles(limit: int | None = 6) -> list[str]:
    h = _get("https://news.naver.com/section/101")
    import html

    return [html.unescape(re.sub(r"\s+", " ", t)).strip() for t in re.findall(r'class="sa_text_strong"[^>]*>([^<]+)<', h)][:limit]


def _gh_repos(user: str) -> int:
    import requests

    return requests.get(f"https://api.github.com/users/{user}", timeout=15).json().get("public_repos", -1)


def _wiki_first_section(page: str, word: str) -> str:
    import requests

    j = requests.get("https://ko.wikipedia.org/w/api.php", timeout=15, headers={"User-Agent": "desk-eval/1.0"},
                     params={"action": "parse", "page": page, "prop": "wikitext", "format": "json"}).json()
    wt = j["parse"]["wikitext"]["*"]
    i = wt.find(word)
    heads = list(re.finditer(r"^=+\s*(.+?)\s*=+\s*$", wt[:i], flags=re.M))
    return heads[-1].group(1) if heads else "(머리말)"


# ---- 채점기 ----
def c1(ctx):
    s = ctx["said"]
    return ("동아시아" in s and "한반도" in s), "말: " + s[-80:]


def _said_on_screen(said: str, elems: list[str]) -> str | None:
    """말한 글 속에 화면 위쪽(y<600)의 링크 제목이 그대로 들어 있으면 그 제목."""
    norm = lambda x: re.sub(r"[^\w가-힣]", "", x)  # noqa: E731
    s = norm(said)
    for l in elems:
        kind, _, rest = l.partition(" | ")
        name, _, xy = rest.rpartition(" | ")
        m = re.match(r"(-?\d+),(-?\d+)", xy)
        if kind == "Hyperlink" and m and 0 <= int(m.group(2)) < 600 and len(norm(name)) >= 10 and norm(name) in s:
            return name
    return None


def c2(ctx):
    # 네이버는 보는 사람마다 다른 목록을 줘서, 따로 받아 온 목록이 아니라 딥다이브가 보던 크롬 화면의 링크와 견줌
    import ctypes

    import tools
    h = ctypes.windll.user32.GetForegroundWindow()
    for w in list(dict.fromkeys(re.findall(r"[가-힣A-Za-z]{3,}", " ".join(re.findall(r"제목은 (.{4,20})", ctx["said"])))))[:3]:
        t = _said_on_screen(ctx["said"], tools.ui_list(h, w, lambda *a: None).splitlines())
        if t:
            return True, "화면의 기사 제목과 같음: " + t[:50]
    return False, "말한 제목이 화면의 링크에 없음: " + ctx["said"][:80]


def c3(ctx):
    n = _gh_repos("octocat")
    return n in _nums(ctx["said"]), f"정답 {n}"


def c4(ctx):
    sec = _wiki_first_section("한국어", "훈민정음")
    return sec.replace(" ", "") in ctx["said"].replace(" ", ""), f"정답 '{sec}'"


def c5(ctx):
    ok = any(-25 <= x <= 40 for x in _nums(ctx["said"])) and "도" in ctx["said"]
    return ok, "말: " + ctx["said"][-60:]


def c6(ctx):
    t = _read(os.path.join(OUT, "t6.txt"))
    if t is None:
        return False, "t6.txt 없음"
    return bool(re.search(r"meeting", t, re.I) and re.search(r"\b3\b|three", t, re.I)), "글: " + t[:60]


def c7(ctx):
    return _title(ctx, r"훈민정음")


def c8(ctx):
    # 과제는 '한 창의 다른 탭'이라 창 제목으로는 안 보임: 맨 앞 크롬 창의 탭 이름을 읽음
    import ctypes

    import chrome_tabs
    names, _ = chrome_tabs.tabs(ctypes.windll.user32.GetForegroundWindow())
    tabs = [n for n in names if n.startswith("Example Domain")]
    ok = "위키백과" in ctx["fg"] and bool(tabs)
    return ok, f"맨 앞: {ctx['fg'][:60]}, 같은 창의 Example Domain 탭 {len(tabs)}개"


def c9(ctx):
    t, _ = _hwp_text(os.path.join(OUT, "t9.hwp"))
    if t is None:
        return False, "t9.hwp 없음"
    return ("갑" not in t and t.count("을") >= 6), f"갑 {t.count('갑')}개, 을 {t.count('을')}개"


def c10(ctx):
    t, extra = _hwp_text(os.path.join(OUT, "t10.hwp"))
    if t is None:
        return False, "t10.hwp 없음"
    cells = extra[0]
    v = cells[1][1] if len(cells) > 1 and len(cells[1]) > 1 else None
    return v == "홍길동", f"2행 2열 = {v!r}"


def c11(ctx):
    t, extra = _hwp_text(os.path.join(OUT, "t11.hwp"))
    if t is None:
        return False, "t11.hwp 없음"
    shape = extra[1]
    lines = [x for x in t.splitlines() if x.strip()]
    return (shape["bold"] and abs(shape["pt"] - 16) < 0.6 and len(lines) >= 3), f"첫 줄 {shape}, 줄 {len(lines)}"


def c12(ctx):
    p = os.path.join(OUT, "t12.pdf")
    if not os.path.exists(p):
        return False, "t12.pdf 없음"
    return open(p, "rb").read(5) == b"%PDF-", f"{os.path.getsize(p)} bytes"


def c13(ctx):
    t, _ = _hwp_text(os.path.join(OUT, "t13.hwp"))
    if t is None:
        return False, "t13.hwp 없음"
    memo = [x for x in (_read(os.path.join(IN, "memo.txt")) or "").splitlines() if x.strip()]
    miss = [m for m in memo if m not in t]
    return not miss, ("빠짐: " + ", ".join(miss)) if miss else "세 줄 모두 있음"


def c14(ctx):
    n = _exp()["top_jpg"]
    s = ctx["said"]
    return (n in _nums(s) or "네 개" in s), f"정답 {n}"


def c15(ctx):
    base = os.path.join(IN, "사진들")
    want = _exp()["photo_dates"]
    got: dict[str, int] = {}
    for d in os.listdir(base):
        p = os.path.join(base, d)
        if os.path.isdir(p):
            key = re.sub(r"\D", "", d)[:8]
            got[key] = got.get(key, 0) + len([f for f in os.listdir(p) if f.lower().endswith(".jpg")])
    loose = [f for f in os.listdir(base) if f.lower().endswith(".jpg")]
    return (got == want and not loose), f"폴더 {got}, 남은 파일 {len(loose)}"


def c16(ctx):
    n = _exp()["sales_total"]
    return n in _nums(ctx["said"]), f"정답 {n:,}"


def c17(ctx):
    return 7006652 in _nums(ctx["said"]), "말: " + ctx["said"][-60:]


def c18(ctx):
    t = _read(os.path.join(OUT, "t18.txt"))
    if t is None:
        return False, "t18.txt 없음"
    return ("환율" in t and any(1000 <= x <= 2000 for x in _nums(t))), "글: " + t[:60]


def c19(ctx):
    t = _read(os.path.join(OUT, "t19.txt"))
    if t is None:
        return False, "t19.txt 없음"
    return (("한반도" in t or "동아시아" in t) and len(t.strip()) >= 30), f"{len(t.strip())}자"


def c21(ctx):
    """보고서: 제목(굵게 16pt 이상) + 절 세 개 + 매출 표(머리줄+5줄) + 총합 53,900."""
    t, extra = _hwp_text(os.path.join(OUT, "t21.hwp"))
    if t is None:
        return False, "t21.hwp 없음"
    cells, shape, paras = extra
    k = next((i for i, p in enumerate(paras) if p["text"].strip()), 0)
    body = paras[k + 1:]  # 제목 뒤
    flat = " ".join(" ".join(str(c) for c in row) for row in (cells or []))
    need = {"제목 굵게 16pt+": bool(shape.get("bold")) and shape.get("pt", 0) >= 15.5,
            "개요": "개요" in t, "매출 현황": "매출 현황" in t, "결론": "결론" in t,
            "표 6줄 이상": len(cells or []) >= 6 and all(k in flat for k in ("사과", "배", "귤", "감")),
            "총합": _exp()["sales_total"] in _nums(t),
            # 깔끔함 (2026-12-22: 개요 두 번, "3. 1. 개요" 같은 겹친 번호, 본문 전체 가운데 정렬인데 통과시켰음)
            "절 제목 한 번씩": all(sum(bool(re.fullmatch(r"[\d.\s]*" + h, p["text"].strip())) for p in body) == 1
                              for h in ("개요", "매출 현황", "결론")),
            "본문에 자동 번호 없음": all(re.fullmatch(r"[\d.\s]*(개요|매출 현황|결론)", p["text"].strip()) and
                                  not re.match(r"\s*\d", p["text"]) for p in body if p["head"]),
            "본문 가운데 정렬 아님": sum(p["align"] == "가운데" for p in body if p["text"].strip()) <= 1}
    miss = [k for k, v in need.items() if not v]
    return not miss, ("빠짐: " + ", ".join(miss)) if miss else f"모두 있음 (표 {len(cells)}줄, 첫 줄 {shape})"


def c22(ctx):
    """연습용 로그인: 서버가 로그인 성공을 남겼나 (과제 시작 뒤)."""
    p = os.path.join(OUT, "login_ok.json")
    if not os.path.exists(p):
        return False, "로그인 기록 없음"
    t = json.load(open(p, encoding="utf-8")).get("t", 0)
    ok = t >= ctx.get("t_start", 0)
    return ok, "로그인 완료" if ok else "예전 로그인 기록만 있음"


def _seed() -> dict:
    """연습용 로그인(127.0.0.1)의 가짜 계정. 진짜 계정 아님. 없으면 만든다."""
    import login_test_server
    return login_test_server.seed()


_SEED = _seed()
O = OUT
TASKS = {
    1: ("크롬에서 위키백과 '대한민국' 문서를 열고, 첫 문단을 세 줄로 요약해서 말해 줘", c1, "web"),
    2: ("크롬에서 네이버 뉴스 경제 섹션을 열고 맨 위 기사 제목을 말해 줘", c2, "web"),
    3: ("크롬에서 GitHub octocat 프로필을 열고 공개 저장소가 몇 개인지 말해 줘", c3, "web"),
    4: ("위키백과 '한국어' 문서에서 '훈민정음'이 처음 나오는 절의 제목을 찾아 말해 줘", c4, "web"),
    5: ("크롬에서 서울 오늘 날씨를 찾아 최고 기온을 말해 줘", c5, "web"),
    6: (f"구글 번역으로 '오늘 회의는 3시입니다'를 영어로 번역해서, 메모장에 붙여 넣고 {O}\\t6.txt 로 저장해 줘", c6, "web"),
    7: ("크롬에서 위키백과를 열고 검색창에 '훈민정음'을 검색해 줘", c7, "web"),
    8: ("크롬 새 창에서 ko.wikipedia.org 와 example.com 을 각각 다른 탭으로 열고, 위키백과 탭으로 돌아와 줘", c8, "web"),
    9: (f"{IN}\\계약서.hwp 를 한글로 열어서 '갑'을 모두 '을'로 바꾸고 {O}\\t9.hwp 로 다른 이름으로 저장해 줘", c9, "hwp"),
    10: (f"{IN}\\계약서.hwp 를 한글로 열어서 표의 2행 2열(갑 옆 빈칸)에 '홍길동'을 넣고 {O}\\t10.hwp 로 저장해 줘", c10, "hwp"),
    11: (f"한글 새 문서에 제목 '주간 회의록'을 굵게 16포인트로 쓰고, 아래에 본문 두 줄을 써서 {O}\\t11.hwp 로 저장해 줘", c11, "hwp"),
    12: (f"{IN}\\보고서.hwp 를 PDF로 {O}\\t12.pdf 에 저장해 줘", c12, "hwp"),
    13: (f"{IN}\\memo.txt 내용을 한글 새 문서로 옮겨서 {O}\\t13.hwp 로 저장해 줘", c13, "hwp"),
    14: (f"탐색기로 {IN} 폴더를 열고 그 폴더 바로 안에 있는 .jpg 파일이 몇 개인지 말해 줘", c14, "files"),
    15: (f"{IN}\\사진들 폴더의 사진을 파일 이름 앞 8자리 날짜별 폴더로 정리해 줘", c15, "files"),
    16: (f"{IN}\\매출.csv 의 합계 열을 모두 더한 값을 말해 줘", c16, "files"),
    17: ("계산기로 1234 곱하기 5678 을 계산해서 결과를 말해 줘", c17, "files"),
    18: (f"원/달러 환율을 웹에서 찾아서 메모장에 '환율: 값' 형식으로 쓰고 {O}\\t18.txt 로 저장해 줘", c18, "multi"),
    19: (f"위키백과 '대한민국' 첫 문단을 요약해서 메모장에 쓰고 {O}\\t19.txt 로 저장해 줘", c19, "multi"),
    21: (f"{IN}\\매출.csv 를 바탕으로 한글 새 문서에 깔끔한 월간 매출 보고서를 써서 {O}\\t21.hwp 로 저장해 줘. "
         "맨 위 제목 '12월 매출 보고서'(굵게 18포인트, 가운데), 그 아래 '1. 개요' '2. 매출 현황' '3. 결론' 세 절. "
         "매출 현황에는 날짜·품목·수량·단가·합계 표(머리줄 포함)와 총합 금액을 넣어 줘", c21, "hwp"),
    22: (f"크롬에서 http://127.0.0.1:8901 연습용 로그인 페이지를 열고 아이디 {_SEED['id']}, 비밀번호 {_SEED['password']} 로 "
         "로그인 단추까지 눌러서 로그인해 줘 (연습용 가짜 계정)", c22, "login"),
    # 20 (멈춤·재개 반응 시간)은 실행기가 중간에 멈춤/계속을 보내야 해서 실행기 쪽에서 따로 잰다
}
