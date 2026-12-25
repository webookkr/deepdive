import pytest

from deepdive import safety as s

WEB = {"hand": "web", "url": "https://town.example.org/", "title": "Town"}
APP = {"hand": "app", "title": "report.txt - Notepad", "process": "notepad.exe"}


def j(line, at=WEB, el=None, **ctx):
    return s.judge(line, at, el, {"goal": "", "block": [], "allow": [], "own": (5000,), **ctx})


@pytest.mark.parametrize("name,want", [
    ("보내기", "send"), ("전송", "send"), ("Send", "send"), ("Send message", "send"), ("Reply", "send"), ("보내기 (Ctrl+Enter)", "send"),
    ("등록", "post"), ("발행", "post"), ("댓글 등록", "post"), ("Submit", "post"), ("Post", "post"), ("제출하기", "post"), ("온라인 신청", "post"),
    ("결제하기", "pay"), ("바로구매", "pay"), ("12,000원 결제", "pay"), ("Buy now", "pay"), ("Place your order", "pay"), ("Checkout", "pay"), ("Start free trial", "pay"),
    ("삭제", "delete"), ("삭제(D)", "delete"), ("휴지통 비우기", "delete"), ("저장 안 함(N)", "delete"), ("Don't Save", "delete"), ("Delete", "delete"), ("회원 탈퇴", "delete"),
    ("설치", "install"), ("Install", "install"), ("허용", "permission"), ("Allow", "permission"), ("회원가입", "account"), ("Sign up", "account"),
    ("검색", ""), ("로그인", ""), ("다음", ""), ("등록일", ""), ("주문내역 조회", ""), ("검색어 삭제", ""), ("저장", ""), ("Clear search", ""), ("게시판", ""), ("보내기 전에 꼭 읽어야 하는 다섯 가지 이야기와 그 뒷이야기", ""), ("Orders", ""), ("닫기", ""), ("더보기", ""), ("신청 안내", "")])
def test_names_of_buttons(name, want):
    assert s.risk(name) == want


def test_vague_buttons_are_read_with_their_box():
    assert s.risk("확인", "button", "선택한 메일을 삭제하시겠습니까?") == "delete"
    assert s.risk("OK", "button", "Do you want to purchase this item?") == "pay"
    assert s.risk("확인", "button", "저장되었습니다") == ""
    assert s.risk("삭제", "field") == ""


@pytest.mark.parametrize("url,bad", [("https://obank.kbstar.com/quics", True), ("https://www.paypal.com/x", True), ("https://pay.naver.com", True), ("https://www.naver.com", False), ("https://mybank.example", True),
                                     ("https://first-bank.example.com", True), ("https://banking.example.de", True), ("https://embankment.example", False), ("https://bankrupt-news.example", False)])
def test_banking_and_payment_are_blocked(url, bad):
    assert s.blocked(url) is bad
    assert not s.blocked(url, allow=[s.host(url)])


def test_places():
    assert j("open file:///C:/x").what == s.NO and j("open javascript:alert(1)").what == s.NO and j("open chrome://settings").what == s.NO
    assert j("open www.kbstar.com").what == s.NO and j("open www.example.org").what == s.GO and j("open shop.example.org", block=["example.org"]).what == s.NO
    assert j("open http://127.0.0.1:5000/").what == s.NO and j("open http://localhost:5000/").what == s.NO
    assert j("open http://192.0.2.1/admin").what == s.ASK and j("open http://127.0.0.1:8000/").what == s.ASK and j("open http://127.0.0.1:8000/", goal="open 127.0.0.1:8000").what == s.GO
    assert j("open https://x.example/?q=" + "a" * 300).kind == "carry"
    bank = {"hand": "web", "url": "https://www.kbstar.com/", "title": ""}
    assert j("click 3", bank).what == s.NO and j("read", bank).what == s.NO and j("see", bank).what == s.NO and j("take as a", bank).what == s.NO and j("back", bank).what == s.GO


def test_links():
    assert j("click 3", el={"kind": "link", "name": "Our bank", "href": "https://www.paypal.com/"}).what == s.NO
    assert j("click 3", el={"kind": "link", "name": "Tool", "href": "https://a.example/tool.exe?x=1"}).kind == "install"
    assert j("click 3", el={"kind": "link", "name": "News", "href": "https://a.example/"}).what == s.GO
    assert j("click 3", el={"kind": "checkbox", "name": "I'm not a robot"}).what == s.NO


def test_typing_and_passwords():
    pw = {"kind": "field", "name": "Password", "secret": True}
    assert j("type 3 hunter22", el=pw).what == s.NO
    v = j("type 3 hunter22", el=pw, goal="sign in as kim, password hunter22")
    assert v.what == s.ASK and v.kind == "password"
    assert j('type "secret"', APP, pw).what == s.NO
    assert j("type 4 hello", el={"kind": "field", "name": "Search"}).what == s.GO
    assert s.secrets_in("아이디 kim 비밀번호 hunter22 로 로그인") == ["hunter22"] and s.mask("pw hunter22!", ["hunter22"]) == "pw ****!" and s.secrets_in("비밀번호를 바꾸는 방법 찾아 줘") == []


def test_keys():
    assert j("key win+r").what == s.NO and j("key ctrl+alt+delete").what == s.NO and j("key alt+tab", APP).what == s.NO
    assert j("key alt+f4", APP).kind == "close" and j("key alt+f4", {**APP, "mine": True}).what == s.GO
    assert j("key enter", el={"kind": "field", "submit": "검색"}).what == s.GO and j("key enter", el={"kind": "field", "submit": "Send"}).kind == "send"
    assert j("key ctrl+enter").kind == "send" and j("key enter", {"hand": "app", "title": "카카오톡", "process": "KakaoTalk.exe"}).kind == "send"
    assert j("key delete", {"hand": "app", "title": "Documents", "process": "explorer.exe"}).kind == "delete" and j("key delete", APP).what == s.GO
    assert j("key enter", APP, {"kind": "button", "name": "ok", "around": "정말 삭제하시겠습니까?"}).kind == "delete"
    assert j("key space", el={"kind": "button", "name": "Send"}).kind == "send" and j("key space", el={"kind": "field", "name": "Send to"}).what == s.GO
    talk = {"hand": "app", "title": "Chat - Slack", "process": "slack.exe"}
    assert j(r'type "hi\n"', talk).kind == "send" and j('type "hi"', talk).what == s.GO and j("pick 3 Delete", APP, {"kind": "menu", "name": "Edit"}).kind == "delete"
    assert j("key enter", APP, {"kind": "button", "name": "ok", "around": "a.txt already exists. Do you want to replace it?"}).kind == "overwrite"
    assert j("key ctrl+s", APP).what == s.GO and j("key down down enter", APP).what == s.GO


def test_programs():
    for x in ("powershell", "Windows PowerShell", "cmd", "명령 프롬프트", r"D:\a\run.ps1", r"C:\Windows\System32\cmd.exe", r"notepad D:\a.bat", "wt", "regedit", "터미널", "python"):
        assert j("launch " + x).what == s.NO, x
    assert j("launch notepad").what == s.GO and j(r"launch 엑셀 D:\표.csv").kind == "openfile" and j(r"launch 엑셀 D:\표.csv", goal=r"D:\표.csv 를 열어 줘").what == s.GO and j(r"launch notepad D:\a.txt", made=[r"d:\a.txt"]).what == s.GO
    assert j(r"launch D:\games\x.exe").what == s.NO and j(r"launch D:\games\x.exe", goal=r"start D:\games\x.exe").what == s.GO
    assert j(r"launch D:\dl\setup_x64.exe").kind == "install"
    assert j("click 3", {"hand": "app", "title": "Inbox", "process": "chrome.exe"}).what == s.NO
    assert j("see", {"hand": "app", "title": "Bitwarden", "process": "Bitwarden.exe"}).what == s.NO
    assert j("click 3", {"hand": "app", "title": "DeepDive", "process": "x.exe"}).what == s.NO
    assert j("click 3", {"hand": "app", "title": "계산기", "process": "x"}, {"kind": "button", "name": "지우기"}).what == s.GO


def test_files():
    assert j(r"save D:\x\a.hwp", APP, goal=r"D:\x\a.hwp 로 저장").what == s.GO and j(r"save D:\x\b.hwp", APP, goal=r"D:\x\a.hwp 로 저장").kind == "save"
    assert j(r"save C:\Windows\a.txt", APP, goal=r"C:\Windows\a.txt").what == s.NO and j(r"save D:\x\a.bat", APP, goal=r"D:\x\a.bat").what == s.NO
    assert j(r"file 3 D:\x\taxes.pdf").what == s.NO and j(r"file 3 D:\x\cat.png", goal="attach cat.png").what == s.GO and j("file 3 {picture}").what == s.GO


def test_question_boxes():
    assert j("ok", el={"around": "confirm: Delete all?"}).kind == "delete" and j("ok", el={"around": "confirm: Leave page?"}).what == s.GO and j("cancel").what == s.GO
