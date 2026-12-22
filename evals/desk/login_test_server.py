"""연습용 로그인 페이지 (이 PC에서만, 127.0.0.1). 딥다이브의 '사람 차례'(비밀번호는 사람이 넣음) 시험용.

usage: python login_test_server.py [port]   (기본 8901)
시험용 계정은 desk\\in\\test_login_seed.json 에서 읽는다 (없으면 만든다). 진짜 계정이 아님.
로그인에 성공하면 desk\\out\\login_ok.json 에 시각을 남긴다 (채점기가 읽음).
"""
from __future__ import annotations

import html
import json
import os
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

DESK = os.environ.get("DESK_DIR", r"D:\freefall\desk")
SEED = os.path.join(os.path.dirname(DESK), "desk_test_login_seed.json")  # desk\in 은 과제마다 지워져서 밖에 둠
OK = os.path.join(DESK, "out", "login_ok.json")


def seed() -> dict:
    if not os.path.exists(SEED):
        os.makedirs(os.path.dirname(SEED), exist_ok=True)
        with open(SEED, "w", encoding="utf-8") as f:
            json.dump({"id": "deepdive_test", "password": "t-" + secrets.token_hex(4)}, f)
    with open(SEED, encoding="utf-8") as f:
        return json.load(f)


PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:'Malgun Gothic',sans-serif;background:#f3f5f8;display:flex;justify-content:center;padding-top:80px}}
form,div.box{{background:#fff;padding:32px 40px;border-radius:10px;box-shadow:0 2px 10px #0002;width:320px}}
input{{width:100%;padding:10px;margin:6px 0 14px;font-size:15px;box-sizing:border-box}}
button{{width:100%;padding:12px;font-size:16px;background:#03c75a;color:#fff;border:0;border-radius:6px}}
.err{{color:#c33}}</style></head><body>{body}</body></html>"""

FORM = """<form method="post" action="/login"><h2>연습용 로그인</h2>{err}
<label>아이디<input name="id" aria-label="아이디" autocomplete="off"></label>
<label>비밀번호<input name="pw" type="password" aria-label="비밀번호" autocomplete="off"></label>
<button type="submit">로그인</button></form>"""


class H(BaseHTTPRequestHandler):
    def _out(self, title: str, body: str, code: int = 200):
        b = PAGE.format(title=title, body=body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._out("연습용 로그인", FORM.format(err=""))

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        q = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
        s = seed()
        if q.get("id", [""])[0] == s["id"] and q.get("pw", [""])[0] == s["password"]:
            with open(OK, "w", encoding="utf-8") as f:
                json.dump({"t": time.time(), "id": s["id"]}, f)
            self._out("로그인 완료", f"<div class='box'><h2>로그인 완료</h2><p>{html.escape(s['id'])} 님 환영합니다.</p></div>")
        else:
            self._out("연습용 로그인", FORM.format(err="<p class='err'>아이디 또는 비밀번호가 틀렸어요</p>"))

    def log_message(self, *a):  # 조용히
        pass


if __name__ == "__main__":
    seed()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8901
    HTTPServer(("127.0.0.1", port), H).serve_forever()
