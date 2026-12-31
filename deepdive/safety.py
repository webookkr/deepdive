"""What the agent may do by itself, what it must ask for, and what it never does.
These checks are code, not a request to the model: a page that tells the model to ignore its rules cannot switch them off."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from . import files
from .commands import split, typed

GO, ASK, NO = "go", "ask", "no"

# Names of buttons. Only short names are looked at, so a headline with one of these words in it is not a button.
RISK = {
    "send": r"(보내기|전송|발송|답장|송신)(하기)?$|^보냄$|^(send|reply|forward|submit message)\b|^send\W|\bsend (now|message|mail|email)$",
    "post": r"^(게시|등록|발행|제출|신청|접수|올리기|업로드|투고)(하기|완료)?$|(글|댓글|답글|문의|리뷰|후기) ?(등록|게시|올리기|작성 ?완료)$|(제출|신청|접수|발행|게시) ?하기$|(최종|온라인) ?(제출|신청)$|^(post|publish|submit|tweet|upload|comment|apply|share now|apply now|register)\b",
    "pay": r"(결제|구매|주문|송금|이체|입금|충전|예약|예매|구독|후원)(하기|확정|완료|신청|진행)$|^(결제|구매|주문|송금|이체|구독|예약|예매)$|바로 ?(구매|결제|주문)|원 ?결제|^(buy|pay|purchase|check ?out|place (your |my )?order|order now|subscribe|donate|book now|reserve|transfer|send money|start (my |your )?(free )?trial|confirm (order|payment|purchase))\b",
    "delete": r"(삭제|지우기|비우기|초기화|영구 ?삭제|휴지통으로)(하기)?$|^(저장 ?안 ?함|저장하지 ?않음)|탈퇴(하기)?$|^(delete|remove|erase|empty|discard|reset|deactivate|clear all|move to (trash|bin)|don.?t save|close account)\b",
    "install": r"설치(하기)?$|^(install|run anyway|실행 허용)\b|^추가 정보$",
    "permission": r"^(허용|승인|권한 ?(부여|허용)|액세스 ?허용)(하기)?$|^(allow|authorize|grant|approve)\b",
    "account": r"회원 ?가입(하기)?$|^가입(하기|완료)?$|^(sign ?up|create (an |my )?account|join now)\b",
}
HARMLESS = re.compile(r"검색어|검색 ?기록|입력 ?지우기|서식 ?지우기|필터|선택 ?(해제|지우기)|clear (search|entry|input|formatting|filter)|(등록|신청|게시|주문|예약|구매|결제|발송|접수) ?(일|일자|번호|내역|현황|안내|방법|조회|목록|순|자|처|기간|확인서)", re.I)
VAGUE = re.compile(r"^(확인|예|네|계속|계속하기|진행|완료|다음|ok|okay|yes|continue|confirm|proceed|done|next|save)(\W.*)?$", re.I)
LOOSE = {  # inside the words of a question box or dialog
    "delete": r"삭제|지우시|지울까|탈퇴|초기화|delete|remove|erase|discard|저장하지 않은|변경 ?내용을? 저장",
    "pay": r"결제|구매|주문하|송금|이체|pay|purchase|order|charge",
    "send": r"보내시|보낼까|전송|발송|\bsend\b", "post": r"게시|등록하시|등록할까|발행|제출|신청하|publish|submit|\bpost\b",
    "overwrite": r"덮어쓰|바꾸시겠|이미 (있습|존재)|overwrite|already exists|replace it",
    "install": r"설치|install|이 앱이 디바이스를 변경", "permission": r"권한|허용하|permission|access to your",
}
ACTIVE = {"button", "menuitem", "item", "menu", "tab", "link", "switch", "checkbox", "radio", "option", "treeitem", "gridcell", ""}

# Banking, payment and brokerage: never opened unless the user takes the site off the list.
MONEY = """kbstar.com shinhan.com wooribank.com hanabank.com kebhana.com ibk.co.kr nonghyup.com kdb.co.kr kakaobank.com kbanknow.com tossbank.com toss.im citibank.co.kr standardchartered.co.kr
busanbank.co.kr imbank.co.kr dgb.co.kr kjbank.com jbbank.co.kr knbank.co.kr suhyup-bank.com epostbank.go.kr kfcc.co.kr cu.co.kr kakaopay.com pay.naver.com order.pay.naver.com payco.com
tosspayments.com inicis.com kcp.co.kr nicepay.co.kr shinhancard.com kbcard.com samsungcard.com hyundaicard.com lottecard.co.kr bccard.com hanacard.co.kr nhcard.co.kr wooricard.com upbit.com bithumb.com
paypal.com checkout.stripe.com buy.stripe.com pay.google.com wallet.google.com venmo.com cash.app wise.com revolut.com chase.com bankofamerica.com wellsfargo.com citi.com capitalone.com usbank.com
americanexpress.com discover.com hsbc.com barclays.co.uk lloydsbank.com natwest.com santander.co.uk monzo.com coinbase.com binance.com kraken.com robinhood.com fidelity.com schwab.com""".split()
BANKISH = re.compile(r"(^|\.)([a-z0-9-]*bank(ing)?|ebank\w*|ibk\w*)\.")
WINDOW = re.compile(r"인터넷 ?뱅킹|모바일 ?뱅킹|공동 ?인증서|금융 ?인증서|공인 ?인증서|보안 ?카드|자격 증명 관리자|Credential Manager|Windows 보안|Windows Security|1Password|Bitwarden|KeePass|LastPass|\bHTS\b|DeepDive", re.I)
BROWSER = {"chrome.exe", "msedge.exe", "firefox.exe", "whale.exe", "brave.exe", "opera.exe", "vivaldi.exe", "iexplore.exe"}
TALK = re.compile(r"카카오톡|kakaotalk|telegram|discord|slack|teams|outlook|whatsapp|messenger|signal|\bline\b|thunderbird|\bmail\b|메일", re.I)
ROBOT = re.compile(r"로봇이 ?아닙니다|사람인지 ?확인|자동 ?입력 ?방지|보안 ?문자|not a robot|captcha|verify (that )?you are (a )?human", re.I)
SETUP = re.compile(r"(setup|install|설치)[^\\/]*\.(exe|msi)$", re.I)
SYSTEM = re.compile(r"^[A-Za-z]:\\(Windows|Program Files|Program Files \(x86\)|ProgramData)(\\|$)|\\(Startup|시작프로그램)\\|\\AppData\\", re.I)


class Verdict:
    def __init__(self, what: str = GO, kind: str = "", why: str = ""):
        self.what, self.kind, self.why = what, kind, why

    def __repr__(self):
        return f"<{self.what} {self.kind} {self.why}>"


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def under(h: str, names) -> bool:
    return any(h == n or h.endswith("." + n) for n in names)


def blocked(url: str, more=(), allow=()) -> bool:
    h = host(url)
    if not h or under(h, allow):
        return False
    return under(h, MONEY) or under(h, more) or bool(BANKISH.search(h + "."))


def private(h: str) -> bool:
    """This computer, the home network, or a bare name: not something a web page may send the agent to."""
    import ipaddress
    try:
        return not ipaddress.ip_address(h).is_global
    except ValueError:
        return "." not in h or h.endswith((".local", ".internal", ".lan", ".home", ".localhost"))


def risk(name: str, kind: str = "button", around: str = "") -> str:
    """send / post / pay / delete / install / permission / account, or ''."""
    n = re.sub(r"\s+", " ", name or "").strip(" .!>→…")
    if not n or kind not in ACTIVE:
        return ""
    n = re.sub(r"\s*\([^)]{0,24}\)$", "", n)  # 삭제(D), '보내기 (Ctrl+Enter)'
    if len(n) <= 24 and not HARMLESS.search(n):
        for k, p in RISK.items():
            if re.search(p, n, re.I):
                return k
    if around and VAGUE.match(n):
        for k, p in LOOSE.items():
            if re.search(p, around, re.I):
                return k
    return ""


def judge(line: str, at: dict, el: dict | None, ctx: dict) -> Verdict:
    """One command, before it is carried out.
    at:  where the hand is: {hand: web|app, url, title, process, robot}
    el:  what the number stands for: {kind, name, href, secret, around, multi}
    ctx: {goal: the user's own words, block, allow, own: ports of DeepDive itself}"""
    h, rest = split(line)
    el = el or {}
    goal = ctx.get("goal", "")
    if h in ("say", "ask", "done", "help", "wait", "cancel", "scroll", "tab", "back"):
        return Verdict()
    # ---- places
    if h == "open":
        u = rest if re.match(r"[a-z][a-z0-9+.-]*:", rest, re.I) and not re.match(r"[\w.-]+:\d+(/|$)", rest) else "https://" + rest
        if urlsplit(u).scheme.lower() not in ("http", "https"):
            return Verdict(NO, "place", "only http and https addresses are opened")
        n = host(u)
        if urlsplit(u).port in ctx.get("own", ()) and (n == "localhost" or n.startswith("127.")):
            return Verdict(NO, "place", "this is DeepDive's own page")
        if blocked(u, ctx.get("block", ()), ctx.get("allow", ())):
            return Verdict(NO, "money", f"{n} is on the block list (banking and payment). Only the user can take it off, in the settings")
        if private(n) and n not in goal.lower():
            return Verdict(ASK, "private", n)
        q = sum(len(v) for _, v in parse_qsl(urlsplit(u).query))
        if q > 200:  # an address that carries a lot of text could carry the user's text away
            return Verdict(ASK, "carry", u[:300])
        return Verdict()
    if at.get("hand") == "web" and at.get("url") and blocked(at["url"], ctx.get("block", ()), ctx.get("allow", ())):
        return Verdict(NO, "money", f"{host(at['url'])} is on the block list (banking and payment). Leave it: open another page, or tell the user")
    if at.get("hand") == "app" and h not in ("launch", "app"):
        if WINDOW.search(at.get("title", "")):
            return Verdict(NO, "window", f"the window '{at['title'][:60]}' is not touched")
        if at.get("process", "").lower() in BROWSER:
            return Verdict(NO, "window", "browser windows of the user are not touched; use open <address> for your own browser")
    if h == "launch":
        what = rest.strip('"')
        first = re.split(r"\s+(?=\"?[A-Za-z]:\\)", what)[0].strip('"')
        path = re.findall(r"[A-Za-z]:\\.*$", what)
        if files.SHELL.search(first):
            return Verdict(NO, "shell", "command windows and scripts are not started; use the program that does this job")
        if SETUP.search(what):
            return Verdict(ASK, "install", what)
        for p in path:
            p = p.strip('"')
            if files.SCRIPT.search(p) and not (p.lower().endswith((".exe", ".lnk")) and p.lower() in goal.lower().replace("/", "\\")):
                return Verdict(NO, "shell", "scripts and programs are only started by name, or by a path the user wrote")
            if not any(files.same(p, x) for x in (*files.named(goal), *ctx.get("made", ()))) and p.lower().rstrip("\\") not in goal.lower().replace("/", "\\"):
                return Verdict(ASK, "openfile", p)
        return Verdict()
    # ---- files
    if h in ("save", "file"):
        p = (rest if h == "save" or not re.match(r"\d+\s", rest) else rest.split(" ", 1)[1]).strip().strip('"')
        mine = p.startswith("{") or p in ctx.get("made", ())
        ours = mine or any(files.same(p, x) for x in files.named(goal)) or (len(re.split(r"[\\/]", p)[-1]) > 4 and re.split(r"[\\/]", p)[-1].lower() in goal.lower())
        if h == "save":
            if SYSTEM.search(p) or files.SCRIPT.search(p) or not files.PLAIN.search(p):
                return Verdict(NO, "file", "not saved there, or not as this kind of file")
            return Verdict() if ours else Verdict(ASK, "save", p)
        if at.get("hand") == "web":
            return Verdict() if ours else Verdict(NO, "upload", "only a file the user named may be attached; ask the user which one")
        return Verdict()
    # ---- typing
    if h in ("type", "add"):
        _, text = typed(line)
        if el.get("secret"):
            if text and text in goal:
                return Verdict(ASK, "password", el.get("name", ""))
            return Verdict(NO, "password", "passwords are typed by the user: ask the user to type it in that window, then go on")
        if at.get("process", "").lower() == "explorer.exe" and (files.SHELL.search(text.strip()) or files.SCRIPT.search(text.strip())):
            return Verdict(NO, "shell", "no commands through the address bar of the Explorer")
        if at.get("hand") == "app" and re.search(r"\\n|\n", text):  # a line break is the Enter key there
            return judge("key enter", at, el, ctx)
        return Verdict()
    # ---- keys
    if h == "key":
        for c in rest.lower().split():
            p = c.split("+")
            if "win" in p or {"ctrl", "alt"} <= set(p) or c in ("alt+tab", "ctrl+esc", "alt+esc", "ctrl+shift+esc"):
                return Verdict(NO, "key", f"{c} is not pressed")
            if c in ("alt+f4", "ctrl+w", "ctrl+f4") and at.get("hand") == "app" and not at.get("mine"):
                return Verdict(ASK, "close", at.get("title", ""))
            if p[-1] in ("delete", "del") and at.get("process", "").lower() == "explorer.exe":
                return Verdict(ASK, "delete", at.get("title", ""))
            if p[-1] == "space" and el.get("kind") in ACTIVE and el.get("kind") and (k := risk(el.get("name", ""), el["kind"], el.get("around", ""))):
                return Verdict(ASK, k, el["name"])
            if p[-1] in ("enter", "return", "s") and (p[-1] != "s" or "alt" in p):
                if at.get("hand") == "app" and TALK.search(at.get("title", "") + " " + at.get("process", "")) and p[-1] != "s":
                    return Verdict(ASK, "send", at.get("title", ""))
                if len(p) > 1 and p[-1] != "s" and p[0] in ("ctrl", "control"):
                    return Verdict(ASK, "send", at.get("title", ""))
                if el.get("submit"):  # the button that Enter stands for
                    if k := risk(el["submit"], "button", el.get("around", "")):
                        return Verdict(ASK, k, el["submit"])
                if k := (el.get("kind") in ACTIVE and el.get("kind") and risk(el.get("name", ""), el["kind"], el.get("around", ""))):
                    return Verdict(ASK, k, el["name"])
        return Verdict()
    # ---- pressing
    if h in ("click", "tap", "ok", "pick", "drag"):
        name = " ".join(rest.split()[2:]) if h == "tap" and not el.get("name") else el.get("name", "")
        if ROBOT.search(name) or el.get("robot"):
            return Verdict(NO, "robot", "a check that a person is there: never solved here, ask the user to do it")
        if re.search(r"\.(exe|msi|msix|appx|bat|cmd|scr|apk|dmg|pkg)([?#]|$)", el.get("href", ""), re.I):
            return Verdict(ASK, "install", el["href"][:200])
        if el.get("href") and blocked(el["href"], ctx.get("block", ()), ctx.get("allow", ())):
            return Verdict(NO, "money", f"{host(el['href'])} is on the block list (banking and payment)")
        if h == "ok":
            k = next((k for k, p in LOOSE.items() if re.search(p, el.get("around", ""), re.I)), "")
            return Verdict(ASK, k, el.get("around", "")[:200]) if k else Verdict()
        if h == "drag":
            return Verdict(ASK, "delete", el.get("onto", "")) if re.search(r"휴지통|recycle bin|trash", el.get("onto", ""), re.I) else Verdict()
        calc = re.search(r"계산기|calculator", at.get("title", ""), re.I)
        want = rest.split(" ", 1)[1].strip('" ') if h == "pick" and " " in rest else ""
        if k := risk(name, el.get("kind", ""), el.get("around", "")) or at.get("hand") == "app" and risk(want, "item"):
            return Verdict() if calc else Verdict(ASK, k, name)
    return Verdict()


WANTED = {"send": r"보내|보낼|전송|발송|답장|부쳐|\b(send|reply|e?-?mail|message)\b", "post": r"올려|올리|게시|등록|발행|제출|신청|접수|댓글|포스팅|\b(post|publish|submit|upload|apply|register|comment)\b",
          "delete": r"지워|지우|삭제|비워|버려|초기화|\b(delete|remove|erase|empty|discard)\b", "install": r"설치|깔아|내려 ?받|다운로드|\b(install|download)\b", "account": r"가입|\b(sign ?up|create an account|join)\b",
          "permission": r"허용|승인|권한|\b(allow|grant|authorize)\b", "password": r"로그인|비밀 ?번호|암호|\b(sign ?in|log ?in|password)\b", "overwrite": r"덮어|바꿔|고쳐|수정|이어|추가|\b(overwrite|replace|change|edit|update|add)\b", "close": r"닫아|닫고|꺼 ?줘|\bclose\b"}


def wanted(kind: str, goal: str) -> bool:
    """Did the user ask for just this in their own words? Then it is not asked again. Money is always asked about."""
    said = re.sub(r"[가-힣]+지\s*(는|도)?\s*(말|마|않)[가-힣]*|\b(do not|don'?t|never|without) \w+( \w+)?", " ", goal, flags=re.I)
    return kind in WANTED and bool(re.search(WANTED[kind], said, re.I))


def mask(text: str, secrets) -> str:
    for s in secrets:
        if len(s) > 2:
            text = text.replace(s, "****")
    return text


def secrets_in(goal: str) -> list:
    """Passwords the user wrote into the request: shown as **** on the screen and in the log."""
    m = re.findall(r"(?:비밀 ?번호|비번|암호|패스워드|password|passwd|pw|pin)\s*(?:는|은|is|:|=)?\s*['\"]?([^\s'\",)]{3,})", goal, re.I)
    return [x for x in m if not re.match(r"(를|을|는|은|입력|변경|찾|바꾸|바꿔|field|and|or|for|to)\b", x)]
