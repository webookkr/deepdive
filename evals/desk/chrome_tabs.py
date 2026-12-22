"""크롬 창의 탭 이름 읽기 (웹 페이지 안은 안 봐서 0.5초쯤). 채점(c8)과, 과제가 남긴 창 정리에 씀."""
import re
import time

import uiautomation as auto

# 데스크 과제가 여는 쪽들. 창의 탭이 모두 이것일 때만 과제가 남긴 창으로 봄 (사용자 탭이 하나라도 있으면 안 건드림)
TASK_TABS = re.compile(r"^(대한민국|훈민정음|한국어) - 위키백과|^위키백과, 우리 모두의|^Example Domain|^경제 : 네이버 뉴스|^새 탭|^연습용 로그인|^로그인 완료")


def tabs(hwnd: int, limit: float = 8.0) -> tuple[list[str], bool]:
    """(탭 이름들, 끝까지 봤나)."""
    out: list[str] = []
    with auto.UIAutomationInitializerInThread():
        t0 = time.time()
        q = [(auto.ControlFromHandle(hwnd), 0)]
        while q and time.time() - t0 < limit:
            c, d = q.pop(0)
            if c.ControlTypeName == "DocumentControl":
                continue
            if c.ControlTypeName == "TabItemControl":
                out.append(c.Name)
            elif d < 14:
                q += [(x, d + 1) for x in c.GetChildren()]
        done = not q
        del q
    return out, done


def only_task_tabs(hwnd: int) -> bool:
    names, done = tabs(hwnd)
    return done and bool(names) and all(TASK_TABS.match(n) for n in names)
