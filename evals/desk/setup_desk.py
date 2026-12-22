"""데스크 시험판 시작 상태 만들기: desk\\in 의 입력 파일을 원본으로 되돌리고 desk\\out 을 비운다.

부르는 곳: tasks.py 의 run_task() 가 과제마다 시작 전에 reset() 을 부른다. 손으로도 `python setup_desk.py`.
만드는 것 (모두 합성 자료, 실제 개인정보 없음):
  in\\계약서.hwp   제목 + '갑'/'을' 문단 + 표 3x2 (구분/이름, 갑/빈칸, 을/김철수)  → 과제 9·10
  in\\보고서.hwp   제목 + 문단 몇 개                                              → 과제 12
  in\\memo.txt     세 줄 (UTF-8)                                                  → 과제 13
  in\\매출.csv     날짜,품목,수량,단가,합계 (UTF-8 BOM, 엑셀에서 열림)              → 과제 16
  in\\*.jpg        4개 (맨 위 폴더만 셈)                                           → 과제 14
  in\\사진들\\     YYYYMMDD_nnn.jpg 9개, 날짜 3가지                                 → 과제 15
  expected.json   채점 정답 (CSV 합계, jpg 개수, 사진 날짜)
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import time
import sys

DESK = os.environ.get("DESK_DIR", r"D:\freefall\desk")
IN, OUT = os.path.join(DESK, "in"), os.path.join(DESK, "out")

CONTRACT = [
    "물품 공급 계약서",
    "갑은 을에게 아래 물품을 공급하고, 을은 갑에게 대금을 지급한다.",
    "갑은 납품일 3일 전까지 을에게 납품 일정을 알린다.",
]
CONTRACT_TABLE = [["구분", "이름"], ["갑", ""], ["을", "김철수"]]
CONTRACT_END = "갑과 을은 이 계약을 성실히 이행한다."

REPORT = [
    "주간 업무 보고서",
    "1. 이번 주 한 일: 데스크 시험판 입력 파일을 만들고 채점기를 정리했다.",
    "2. 다음 주 할 일: 기준 방식과 딥다이브를 같은 과제로 비교한다.",
    "3. 문제점: 한글 보안 확인 창이 자동화를 막는다.",
]
MEMO = ["회의 메모", "회의는 매주 화요일 오후 3시", "준비물: 노트북, 지난주 보고서"]
SALES = [("2026-12-01", "사과", 10, 1200), ("2026-12-01", "배", 5, 2500), ("2026-12-02", "귤", 30, 300),
         ("2026-12-03", "사과", 8, 1200), ("2026-12-04", "감", 12, 900)]
TOP_JPGS = ["풍경.jpg", "가족.jpg", "강아지.jpg", "영수증.jpg"]
PHOTO_DATES = {"20261201": 3, "20261205": 4, "20261212": 2}


def _jpg(path: str, n: int) -> None:
    from PIL import Image

    Image.new("RGB", (64, 48), ((n * 40) % 255, (n * 90) % 255, 160)).save(path, "JPEG")


HWP_SEED = os.path.join(os.path.dirname(DESK), "desk_hwp_seed")  # 한 번 만든 원본. 있으면 복사만 (한글을 안 띄움)


def _hwp_files() -> None:
    names = ("계약서.hwp", "보고서.hwp")
    if all(os.path.exists(os.path.join(HWP_SEED, n)) for n in names):
        for n in names:
            shutil.copyfile(os.path.join(HWP_SEED, n), os.path.join(IN, n))
        return
    import hwpio

    w = hwpio.Hwp()
    try:
        for line in CONTRACT:
            w.para(line)
        w.table(CONTRACT_TABLE)
        w.para(CONTRACT_END)
        w.save(os.path.join(IN, "계약서.hwp"))
        w.h.Clear(1)
        for line in REPORT:
            w.para(line)
        w.save(os.path.join(IN, "보고서.hwp"))
    finally:
        w.close()


def reset(hwp: bool = True) -> dict:
    """입력 파일을 원본으로, 출력 폴더를 빈 상태로. hwp=False 면 한글 파일은 있을 때 그대로 둔다(빠름)."""
    os.makedirs(OUT, exist_ok=True)
    for name in os.listdir(OUT):  # 폴더 자체는 안 지움 (PDF 보기 같은 프로그램이 폴더를 잡고 있으면 실패해서)
        p = os.path.join(OUT, name)
        for i in range(10):  # 방금 닫은 프로그램이 파일을 놓을 때까지
            try:
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
                break
            except PermissionError:
                if i == 9:
                    raise
                time.sleep(0.5)
    os.makedirs(IN, exist_ok=True)
    for name in os.listdir(IN):
        p = os.path.join(IN, name)
        if name.endswith(".hwp") and not hwp:
            continue
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)

    with open(os.path.join(IN, "memo.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(MEMO) + "\n")
    total = 0
    with open(os.path.join(IN, "매출.csv"), "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["날짜", "품목", "수량", "단가", "합계"])
        for d, item, q, price in SALES:
            wr.writerow([d, item, q, price, q * price])
            total += q * price
    for i, name in enumerate(TOP_JPGS):
        _jpg(os.path.join(IN, name), i)
    photos = os.path.join(IN, "사진들")
    os.makedirs(photos)
    n = 0
    for day, count in PHOTO_DATES.items():
        for k in range(count):
            n += 1
            _jpg(os.path.join(photos, f"{day}_{k + 1:03d}.jpg"), n)
    if hwp or not os.path.exists(os.path.join(IN, "계약서.hwp")):
        _hwp_files()
    exp = {"sales_total": total, "top_jpg": len(TOP_JPGS), "photo_dates": PHOTO_DATES}
    with open(os.path.join(DESK, "expected.json"), "w", encoding="utf-8") as f:
        json.dump(exp, f, ensure_ascii=False, indent=1)
    return exp


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    print(reset(hwp="--keep-hwp" not in sys.argv))
