"""The web hand: works DeepDive's own browser window by numbers. Everything that can be used gets a number and a name, read from the page itself.
It decides nothing: it says what is there and does what it is told. The user's own browser, mouse and keyboard are not touched."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path

from . import cdp
from .commands import split, unquote
from .config import HOME
from .page_js import HEAD, QUIET, READ, SEE, SPOT, WRITING

LOADING = r"불러오는 중|조회 중|검색 중|로딩 중|처리 중|Loading\b"
FIELDS = ("field", "textbox", "searchbox", "combobox")


class Trouble(RuntimeError):
    """Something could not be done; the text goes to the model."""


def browser() -> str:
    """Chrome, or Edge, which every Windows has."""
    for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
        for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            p = os.path.join(os.environ.get(v, ""), tail)
            if os.environ.get(v) and os.path.exists(p):
                return p
    raise Trouble("neither Chrome nor Edge was found")


class Web:
    name = "web"

    def __init__(self, folder: Path | str = "", exe: str = "", extra: tuple = (), stop=None, held: dict | None = None):
        self.dir = Path(folder or HOME / "browser")
        self.exe, self.extra, self.proc, self.page, self.tab, self.dialog, self.order = exe, extra, None, None, "", "", []
        self.stop = stop or (lambda: False)
        self.said: list = []  # words of alerts that were closed
        self.stuck: set = set()  # tabs that cannot be used because of a box left open
        self.notes, self.edited = [], False
        self.mine: set = set()  # tabs opened by DeepDive: only these are tidied away
        self.mark, self.picker = "", 0
        self.keep = held if held is not None else {}  # what take and image brought: name -> text or path

    # ---- the browser and its tabs
    def _port(self) -> str:
        return (self.dir / "DevToolsActivePort").read_text().split()[0]

    def _http(self, path: str, method: str = "GET", wait: float = 5):
        o = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return o.open(urllib.request.Request(f"http://127.0.0.1:{self._port()}{path}", method=method), timeout=wait).read()

    def _tabs(self) -> list:
        tabs = [t for t in json.loads(self._http("/json/list", wait=3)) if t["type"] == "page" and not t["url"].startswith("devtools:")]
        for t in reversed(tabs):  # Chrome lists the newest first: keep the numbers steady
            if t["id"] not in self.order:
                self.order.append(t["id"])
        return sorted(tabs, key=lambda t: self.order.index(t["id"]))

    def start(self) -> None:
        try:
            tabs = self._tabs()
        except (OSError, IndexError, ValueError):
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "DevToolsActivePort").unlink(missing_ok=True)
            self.page = None
            self.proc = subprocess.Popen([self.exe or browser(), f"--user-data-dir={self.dir}", *cdp.FLAGS, "--window-size=1280,900", *self.extra, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            end = time.time() + 25
            while True:
                try:
                    if tabs := self._tabs():
                        break
                except (OSError, IndexError, ValueError):
                    pass
                if time.time() > end:
                    raise Trouble("the browser did not start") from None
                time.sleep(0.1)
        if not self.page or not any(t["id"] == self.tab for t in tabs):
            self._attach(next((t for t in tabs if t["id"] not in self.stuck), tabs[0]))

    def _attach(self, t: dict) -> None:
        if self.page:
            try:
                self.page.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            page = cdp.Page.at(t["webSocketDebuggerUrl"])
        except RuntimeError:  # a tab blocked by a box from before: use a new one
            self.stuck.add(t["id"])
            t = json.loads(self._http("/json/new?about:blank", "PUT"))
            self.mine.add(t["id"])
            page = cdp.Page.at(t["webSocketDebuggerUrl"])
        self.page, self.tab, self.dialog = page, t["id"], ""
        self.page.on_event = self._event
        for m in ("Page.enable", "Runtime.enable"):
            self.page.call(m)
        self.page.call("Page.bringToFront")
        self.picker = 0
        self.page.call("Page.setInterceptFileChooserDialog", enabled=True)  # files come through the file command, not a Windows box

    def alive(self) -> None:
        """If the connection to the tab broke, attach to it again; the page and its numbers are still there."""
        import websocket

        if not self.page or self.dialog:
            return
        try:
            self.page.call("Runtime.evaluate", wait=5, expression="1")
            return
        except (OSError, websocket.WebSocketException):
            pass
        except RuntimeError as e:
            if "closed" not in str(e):
                return
        try:
            t = next((t for t in self._tabs() if t["id"] == self.tab), None)
        except (OSError, IndexError, ValueError):
            t = None
        self.page = None
        if t:
            self._attach(t)

    def _event(self, m: dict) -> None:
        if m["method"] == "Page.javascriptDialogOpening":
            self.dialog = f"{m['params']['type']}: {m['params']['message']}"
        elif m["method"] == "Page.fileChooserOpened":
            self.picker = m["params"].get("backendNodeId", 0)
        elif m["method"] == "Page.javascriptDialogClosed":
            self.dialog = ""

    def told(self) -> None:
        """An alert has only one button: it is closed and its words are passed on. A question (confirm, prompt) waits for ok or cancel."""
        for _ in range(5):
            if self.page and not self.dialog:
                try:
                    self.page.call("Runtime.evaluate", wait=5, expression="1")
                except RuntimeError:
                    return
            if not self.dialog.startswith("alert:"):
                return
            self.said.append(self.dialog[6:].strip()[:200])
            self.page.call("Page.handleJavaScriptDialog", accept=True)
            self.dialog = ""

    def _nap(self, s: float) -> None:
        from .llm import Stopped
        if self.stop():
            raise Stopped
        time.sleep(s)

    def _settle(self) -> None:
        """Until the change a press caused has calmed down: usually 0.15 to 0.5 s, at most 8 s."""
        end = time.time() + 8
        while time.time() < end and not self.dialog:
            try:
                if self.page.call("Runtime.evaluate", expression="document.readyState", returnByValue=True)["result"].get("value") != "loading":
                    self.page.call("Runtime.evaluate", expression=f"({QUIET})(140)", awaitPromise=True)
                    return
            except RuntimeError:  # between two pages
                pass
            self._nap(0.1)

    def _grown(self, url: str, title: str) -> None:
        """Sites that only change the address: the old view is still there until the new one is drawn. At most 4 s."""
        n, since, start = -1, time.time(), time.time()
        while time.time() - start < 4 and not self.dialog:
            try:
                now, k, t = self._js("[location.href,document.querySelectorAll('*').length,document.title]")
            except (RuntimeError, TypeError):
                now, k, t = "", -1, title
            if now == url:
                return
            if n < 0 or abs(k - n) > max(20, n * 0.02):
                n, since = k, time.time()
            if time.time() - since > (0.5 if t != title else 1.5):
                return
            self._nap(0.12)

    def _js(self, code: str):
        return self.page.js(code)

    def _el(self, n) -> str:
        return f"((window.__dd||{{el:{{}}}}).el[{int(n)}])"

    def _redrawn(self, n: int) -> bool:
        """The page drew the same field anew since it was seen: go on with the new one, if kind and name fit exactly one."""
        old = self._js(f"((window.__dd||{{}}).sig||{{}})[{n}]||null")
        if not old or not old[1] or old[2] != self._js("location.href"):
            return False
        kind = lambda k: "field" if k in FIELDS else k  # noqa: E731
        same = [i["id"] for i in self._js(f"({SEE})('')")["items"] if kind(i["k"]) == kind(old[0]) and i["n"] == old[1]]
        if len(same) == 1:
            self._js(f"(()=>{{window.__dd.el[{n}]=window.__dd.el[{same[0]}]}})()")
        return len(same) == 1

    def _spot(self, n: str) -> dict:
        s = self._js(f"({SPOT})({int(n)})")
        if not s and self._redrawn(int(n)):
            s = self._js(f"({SPOT})({int(n)})")
        if not s:
            raise Trouble(f"[{n}] is not on the page any more: look at the list again")
        if s.get("go"):
            raise Trouble(f"[{n}] would open another program ({s['go'][:80]}), so it is not pressed. If that number or address is what is needed, you have it already")
        if s["off"]:
            raise Trouble(f"[{n}] cannot be used now (switched off)")
        return s

    # ---- what the safety rules look at
    def where(self) -> dict:
        out = {"hand": "web", "url": "", "title": ""}
        if self.page and not self.dialog:
            try:
                out["url"], out["title"] = self._js("[location.href,document.title]")
            except (RuntimeError, TypeError):
                pass
        return out

    ABOUT = r"""((e)=>{if(!e)return null;const c=s=>(s||'').replace(/\s+/g,' ').trim(),t=e.tagName;
const nm=c(e.getAttribute('aria-label')||(t==='INPUT'&&/^(button|submit|reset)$/.test(e.type)?e.value:'')||(/^(INPUT|TEXTAREA|SELECT)$/.test(t)?'':e.innerText)||e.title||e.alt||(e.querySelector&&(e.querySelector('img[alt]')||{}).alt)||'').slice(0,90);
const box=e.closest('[role=dialog],[role=alertdialog],dialog,[aria-modal=true],.modal,.popup,.layer'),f=e.closest('form'),a=e.closest('a[href]');
const isB=b=>/^(submit|image)$/.test(b.type||'')||b.tagName==='BUTTON'&&(!b.type||b.type==='submit');
const label=b=>c(b.getAttribute('aria-label')||b.innerText||b.value||b.title).slice(0,40);
const sec=!!(t==='INPUT'&&(e.type==='password'||/one-time-code|cc-|current-password|new-password/.test(e.autocomplete||'')||/passw|비밀번호/i.test((e.name||'')+(e.id||''))&&e.type!=='checkbox'&&e.type!=='submit'&&e.type!=='button'));
let sub='';if(f){const b=[...f.querySelectorAll('button,input[type=submit],input[type=image]')].filter(isB)[0];if(b)sub=label(b)}
const multi=t==='TEXTAREA'||e.isContentEditable;if(!sub&&multi){let p=e.parentElement;for(let i=0;p&&i<6&&!sub;p=p.parentElement,i++){const b=[...p.querySelectorAll('button,[role=button]')].map(label).find(x=>/^(send|보내기|전송|등록|게시|submit|post|reply|답장|comment)/i.test(x));if(b)sub=b}}
const vals=[...(f||box||document).querySelectorAll('input,textarea,select,[contenteditable=true]')].filter(i=>!/^(password|hidden|submit|button|checkbox|radio|image|file)$/.test(i.type||'')&&c(i.value===undefined?i.innerText:i.value)).slice(0,6).map(i=>c(i.getAttribute('aria-label')||i.placeholder||i.name||i.id).slice(0,30)+': '+c(i.value===undefined?i.innerText:i.value).slice(0,200));
return {name:nm,tag:t,secret:sec,multi,submit:sub,href:a?a.href:'',around:box?c(box.innerText).slice(0,300):'',values:vals}})"""

    def place(self, n: str = "") -> tuple:
        """(x, y, (left, top, right, bottom)) on the screen, in real pixels: the middle of item n and the browser window."""
        if not self.page or self.dialog:
            return None, None, None
        v = self._js(f"""((s)=>{{const b=(outerWidth-innerWidth)/2,k=devicePixelRatio,w=[screenX*k,screenY*k,(screenX+outerWidth)*k,(screenY+outerHeight)*k];
return s?[(screenX+b+s.x)*k,(screenY+outerHeight-innerHeight-b+s.y)*k,w]:[null,null,w]}})({f'({SPOT})({int(n)})' if n else 'null'})""")
        return v[0], v[1], tuple(int(x) for x in v[2])

    def about(self, n: str = "") -> dict:
        """What a number (or, without one, the focused field) stands for."""
        if not self.page:
            return {}
        if self.dialog:
            return {"around": self.dialog}
        try:
            if n:
                self._redrawn(int(n)) if not self._js(f"!!({self._el(n)}&&{self._el(n)}.isConnected)") else None
                d = self._js(f"{self.ABOUT}({self._el(n)})") or {}
                sig = self._js(f"((window.__dd||{{}}).sig||{{}})[{int(n)}]||null")
                if d and sig:
                    d["kind"], d["name"] = sig[0], sig[1] if len(sig[1] or "") > 1 else d["name"]
                return d
            d = self._js(f"(()=>{{let e=document.activeElement;while(e&&e.tagName==='IFRAME'){{try{{e=e.contentDocument.activeElement}}catch(_){{break}}}}return {self.ABOUT}(e===document.body?null:e)}})()") or {}
            d["kind"] = {"A": "link", "BUTTON": "button"}.get(d.get("tag", ""), "field")
            return d
        except (RuntimeError, TypeError, ValueError):
            return {}

    def onto(self, x: float, y: float) -> dict:
        try:
            d = self._js(f"{self.ABOUT}((e=>e&&(e.closest('a,button,input,[role=button]')||e))(document.elementFromPoint({x}*innerWidth/1000,{y}*innerHeight/1000)))") or {}
        except (RuntimeError, TypeError):
            return {}
        d["kind"] = {"A": "link", "BUTTON": "button"}.get(d.get("tag", ""), "")
        d["name"] = d.get("name", "")[:60] if len(d.get("name", "")) <= 24 else ""  # a whole canvas or paragraph is no button
        return d

    # ---- things carried along: long texts are never typed again by the model
    def _fill(self, text: str) -> str:
        def one(m):
            if m[1] not in self.keep:
                raise Trouble(f"nothing was taken under the name {{{m[1]}}}. There is: {', '.join(self.keep) or 'nothing'}")
            return self.keep[m[1]]
        return re.sub(r"\{(\w+)\}", one, text)

    def _take(self, rest: str) -> str:
        m = re.fullmatch(r"(?:(\d+)\s+)?as\s+\{?(\w+)\}?", rest)
        if not m:
            raise Trouble("write: take N as name")
        t0, last = time.time(), None
        while time.time() - t0 < 6:  # not while the page is still filling up
            now = str(self._js(f"document.readyState+document.body.innerText.length+(/{LOADING}/.test(document.body.innerText.slice(0,4000))?'…':'')") or "")
            if now == last and now.startswith("complete") and not now.endswith("…"):
                break
            last = now
            self._nap(.4)
        t = str(self._js(f"(()=>{{const e={self._el(m[1])};return e&&e.type!=='password'?(e.value||e.innerText||e.textContent||''):''}})()" if m[1] else f"({READ})('')") or "").strip()
        if len(t) < 2:
            raise Trouble("no text there: take a number further out, or the page without a number")
        self.keep[m[2]] = t
        return f"{{{m[2]}}} now holds {len(t)} characters: '{t[:140]}' … '{t[-80:]}'"

    def _image(self, rest: str) -> str:
        from PIL import Image
        m = re.fullmatch(r"(\d+)\s+as\s+\{?(\w+?)\}?(?:\.png)?", rest)
        if not m:
            raise Trouble("write: image N as name")
        self._spot(m[1])
        b = self._js(f"(()=>{{const r={self._el(m[1])}.getBoundingClientRect();return {{x:r.left+scrollX,y:r.top+scrollY,width:r.width,height:r.height,scale:1}}}})()")
        im = Image.open(io.BytesIO(base64.b64decode(self.page.call("Page.captureScreenshot", format="png", clip=b)["data"]))).convert("RGB")
        d = Path.home() / "Pictures" / "DeepDive"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{m[2]}_{time.strftime('%m%d_%H%M%S')}.png"
        im.save(f)
        self.keep[m[2]] = str(f)
        return f"stored: {f} ({im.width}x{im.height}). To attach it: file N {{{m[2]}}}"

    # ---- one line
    def do(self, line: str) -> str:
        head, rest = split(line)
        if head == "open":
            u = rest if re.match(r"https?://", rest, re.I) else "https://" + rest
            if not re.match(r"https?://[^\s/]+", u, re.I):
                raise Trouble("that is not a web address")
            self.start()
            self.mine.add(self.tab)
            try:
                r = self.page.call("Page.navigate", wait=15, url=u)
            except RuntimeError:
                self._attach(next(t for t in self._tabs() if t["id"] == self.tab))
                self.page.call("Page.stopLoading")
                raise Trouble("did not open within 15 seconds: use another address or another site") from None
            if r.get("errorText"):
                raise Trouble(f"could not be opened: {r['errorText']}")
            self._nap(0.15)
            self._settle()
            return ""
        if not self.page and head != "tab":
            raise Trouble("no page is open yet: open <address> first")
        self.start()
        if head in ("ok", "cancel"):
            if not self.dialog:
                raise Trouble("no question box is open")
            self.page.call("Page.handleJavaScriptDialog", accept=head == "ok", promptText=rest)
            self.dialog = ""
            self._settle()
            return ""
        if self.dialog:
            raise Trouble(f"a question box is open ({self.dialog}): ok or cancel first")
        if head == "see":
            return self.view(rest)
        if head == "read" and (m := re.fullmatch(r"\{(\w+)\}\s*(.*)", rest)):
            return pages(self._fill("{" + m[1] + "}"), m[1], m[2])
        if head == "read":
            t = str(self._js(f"({READ})({json.dumps(rest)})"))
            return t if len(t) <= 9000 else t[:9000] + f"\n... ({len(t) - 9000} more characters. read <words> gives only that part; take as <name> keeps all)"
        if head == "take":
            return self._take(rest)
        if head == "image":
            return self._image(rest)
        if head in ("type", "add", "file"):
            rest = self._fill(rest)
        self.edited = head in ("type", "add", "pick") or self.edited and head not in ("click", "key", "open", "back")
        before = {t["id"] for t in self._tabs()} if head in ("click", "key", "tap") else set()
        if before:
            try:
                self.mark = str(self._js("document.body.innerText"))
            except RuntimeError:
                self.mark = ""
        was = self._js("[location.href,document.title]") if head in ("click", "key", "back", "tap") else None
        if head == "click":
            n, _, how = rest.partition(" ")
            if not n.isdigit():
                raise Trouble("write: click N")
            s = self._spot(n)
            if s["cover"]:
                raise Trouble(f"[{n}] is covered by something else: '{s['cover']}'. Close that or choose in it first")
            self.page.click(s["x"], s["y"], "right" if how == "right" else "left", 2 if how == "double" else 1)
        elif head == "tap":
            m = re.match(r"(\d{1,4})[\s,]+(\d{1,4})\b\s*(double|right)?", rest)
            if not m or max(int(m[1]), int(m[2])) > 1000:
                raise Trouble("write: tap x y (0 to 1000) name")
            w, h = self._js("[innerWidth,innerHeight]")
            self.page.click(int(m[1]) * w / 1000, int(m[2]) * h / 1000, "right" if m[3] == "right" else "left", 2 if m[3] == "double" else 1)
        elif head in ("type", "add"):
            self._type(head, rest)
        elif head == "pick":
            n, _, want = rest.partition(" ")
            r = self._js(f"""((e,w)=>{{if(!e||e.tagName!=='SELECT')return 'no';const c=s=>s.replace(/\\s+/g,' ').trim(),o=[...e.options].find(o=>c(o.text)===w)||[...e.options].find(o=>c(o.text).includes(w));
if(!o)return 'none';e.value=o.value;o.selected=true;e.dispatchEvent(new Event('input',{{bubbles:true}}));e.dispatchEvent(new Event('change',{{bubbles:true}}));return 'ok'}})({self._el(n)},{json.dumps(unquote(want.strip()))})""")
            if r != "ok":
                raise Trouble(f"[{n}] is not a list to pick from: open it with click, then click the choice" if r == "no" else f"[{n}] has no choice '{want}'")
        elif head == "key":
            for k in rest.split():
                try:
                    self.page.press(k)
                except (KeyError, TypeError):
                    raise Trouble(f"unknown key: {k}") from None
        elif head == "scroll":
            if rest.isdigit():
                self._spot(rest)
            else:
                self._js({"top": "scrollTo(0,0)", "bottom": "scrollTo(0,document.documentElement.scrollHeight)", "up": "scrollBy(0,-innerHeight*.85)"}.get(rest, "scrollBy(0,innerHeight*.85)"))
        elif head == "drag":
            a, b = rest.split()[:2]
            self._spot(b)
            s = self._spot(a)
            t = self._js(f"(()=>{{const r={self._el(b)}.getBoundingClientRect();return {{x:r.left+r.width/2,y:r.top+r.height/2}}}})()")
            self.page.drag(s["x"], s["y"], t["x"], t["y"])
        elif head == "file":
            n, _, path = rest.partition(" ")
            if not (n.isdigit() and path):
                if not self.picker:
                    raise Trouble("no field waits for a file: click the attach button first, or write file N path")
                n, path = "", rest
            path = path.strip().strip('"')
            if not Path(path).is_file():
                raise Trouble(f"there is no such file: {path[:120]}")
            at = {"objectId": self.page.call("Runtime.evaluate", expression=self._el(n))["result"]["objectId"]} if n else {"backendNodeId": self.picker}
            self.page.call("DOM.setFileInputFiles", files=[path], **at)
            self.picker = 0
        elif head == "back":
            self._js("history.back()")
            self._nap(0.3)
        elif head == "tab":
            tabs = self._tabs()
            if not rest:
                return "\n".join(f"{i + 1}. {'*' if t['id'] == self.tab else ' '} {t['title'][:70]} — {t['url'][:90]}" for i, t in enumerate(tabs))
            self._attach(tabs[int(rest) - 1])
        elif head == "close":
            self.page.call("Page.close")
            self.page = None
            self._nap(0.3)
            self.start()
        elif head == "wait" and rest.lower() == "still":
            end, last, since = time.time() + 120, "", time.time()
            while time.time() < end and time.time() - since < 1.5:
                now = str(self._js("document.body.innerText"))
                if now != last:
                    last, since = now, time.time()
                self._nap(0.2)
            old = set(self.mark.split("\n"))
            new = "\n".join(x for x in last.split("\n") if x.strip() and x not in old)
            return f"{len(new)} new characters: " + (new if len(new) <= 1500 else new[:500] + " … " + new[-900:]) if new else "no new text"
        elif head == "wait":
            sec = float(rest) if re.fullmatch(r"\d+(\.\d+)?", rest) else 0
            end = time.time() + (min(sec, 15) if sec else 15)
            while time.time() < end and (sec or rest and rest.lower() not in str(self._js("document.body.innerText")).lower()):
                self._nap(0.2)
            if not sec and rest and time.time() >= end:
                raise Trouble(f"'{rest}' did not appear within 15 seconds")
        else:
            raise Trouble(f"unknown command here: {head}")
        time.sleep(0.05)
        return self._after(before, was)

    def _after(self, before: set, was) -> str:
        """A press opened a new tab: go there. Otherwise wait until the page has calmed down."""
        new = [t for t in self._tabs() if t["id"] not in before] if before else []
        if new:
            self.mine |= {t["id"] for t in new}
            self._attach(new[0])
            end = time.time() + 10
            while time.time() < end:  # a new tab is white at first
                try:
                    if self._js("location.href") not in ("about:blank", "", None):
                        break
                except RuntimeError:
                    pass
                self._nap(0.1)
            self._settle()
            return f"(opened in a new tab: {str(self._js('document.title'))[:60]})"
        if not self.dialog:
            self._settle()
            if was:
                self._grown(*was)
        return ""

    def _type(self, head: str, rest: str) -> None:
        n, _, text = rest.partition(" ")
        if not n.isdigit():
            raise Trouble(f"write: {head} N text (the number of a field)")
        text = unquote(text)
        bad = self._js(f"""(e=>{{if(!e||e.isContentEditable||!(e.tagName==='A'&&e.href||e.tagName==='INPUT'&&/^(button|submit|reset|image|checkbox|radio)$/.test(e.type)))return '';
return (e.tagName==='A'?'link ':'button ')+(e.innerText||e.value||'').trim().slice(0,40)}})({self._el(n)})""")
        if bad:
            raise Trouble(f"[{n}] is not a field to write in: '{bad}'. Use the number of a field or combobox")
        s = self._spot(n)
        body = text.replace("\\n", "\n")
        if s["type"] in ("date", "time", "month", "week", "datetime-local", "color", "range"):
            self._js(f"(()=>{{const e={self._el(n)},p=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');p.set.call(e,{json.dumps(text)});e.dispatchEvent(new Event('input',{{bubbles:true}}));e.dispatchEvent(new Event('change',{{bubbles:true}}))}})()")
        else:
            self.page.click(s["x"], s["y"])
            if s.get("caret"):  # an editor with a hidden field: only add, ctrl+a could remove pictures
                self.page.press("end")
            elif head == "type":
                self.page.press("ctrl+a")
                self.page.press("delete")
            else:
                self.page.press("ctrl+end")
            if s.get("caret"):  # such editors drop line breaks inside a text
                for j, one in enumerate(body.split("\n")):
                    if j:
                        self.page.press("enter")
                    if one:
                        self.page.type(one)
                    self._nap(0.03)
            else:
                self.page.type(body)
        got = self._js(f"""(()=>{{let e={self._el(n)};const a=document.activeElement;
if(e&&!e.isConnected&&a&&(a.value!==undefined||a.isContentEditable))e=a;return e?(e.value===undefined?e.innerText:e.value):null}})()""")
        if s.get("caret"):
            self._nap(0.4)
            got = self._js(f"({READ})('')")
        if got is not None and s["type"] != "password" and re.sub(r"\s", "", body) not in re.sub(r"\s", "", str(got)):
            raise Trouble(f"the text did not go into [{n}] as it is: it now holds '{str(got)[:80]}'")

    # ---- the list
    ROBOT = r"""(()=>{const v=e=>{const r=e.getBoundingClientRect();return r.width>60&&r.height>40};return [...document.querySelectorAll('iframe')].some(f=>v(f)&&/recaptcha|hcaptcha|turnstile|challenges\.cloudflare|arkoselabs|captcha/i.test(f.src+f.title))||/^(just a moment|잠시만 기다리)/i.test(document.title)})()"""

    def _items(self, find: str = ""):
        v, t0 = self._js(f"({SEE})({json.dumps(find)})"), time.time()
        while not v and time.time() - t0 < 6:
            self._nap(.3)
            self._settle()
            v = self._js(f"({SEE})({json.dumps(find)})")
        if not v:
            raise Trouble("the page is not there yet: see again in a moment")
        return v

    def view(self, find: str = "", most: int = 90) -> str:
        if self.dialog:
            return f"A question box is open: {self.dialog}  -> ok or cancel"
        t0 = time.time()
        while time.time() - t0 < 3 and self._js(rf"/^\s*({LOADING})[.… ]*$/m.test(document.body?document.body.innerText.slice(0,20000):'')"):
            self._nap(.2)
        v = self._items(find)
        if not v["items"] and not find:
            self._nap(1.2)
            self._settle()
            v = self._items(find)
        L = [f"{v['title']} — {v['url'][:300]}" + (f"  (shown: {v['top']} to {v['top'] + v['view']} of {v['h']})" if v["h"] > v["view"] + 40 else "")]
        if self._js(self.ROBOT):
            L.append("! The site checks whether a person is there. Never solve it: ask the user to do it in this browser window, or use another site.")
        names = tuple(o["n"] for o in v["items"] if o["k"] == "button" and o["n"])
        old = [x for x in v["note"] if self.edited and x in self.notes and len(x) < 90 and not x.rstrip().endswith(names or ("\0",))]
        L += [f"! {x}" + (" (this message is from before the change)" if x in old else "") for x in v["note"]]
        self.notes, self.edited = v["note"], self.edited and bool(old)
        if not v["note"] and (h := [x for x in self._js(HEAD) or [] if x not in v["title"]]):
            L.append("! Heading: " + " / ".join(h[:2]))
        if self.picker:
            L.append("! The page waits for a file: file {name} or file path" + (f" (taken: {', '.join(self.keep)})" if self.keep else ""))
        items = sorted(v["items"], key=lambda o: (not o["on"],)) if len(v["items"]) > most else v["items"]
        for o in items[:most]:
            L.append(f"[{o['id']}] {o['k']} {o['n']}" + (f" = '{o['v']}'" if o["v"] else " (empty)" if o["k"] in FIELDS else "") + (f" ({', '.join(o['st'])})" if o["st"] else "") + ("" if o["on"] else " ↓" if o["y"] > v["top"] else " ↑"))
        if len(items) > most:
            L.append(f"... {len(items) - most} more (see <words> narrows the list)")
        L += v.get("more") or []
        return "\n".join(L)

    def shot(self, box=()) -> bytes:
        """The visible page as a picture, with the numbers of the list drawn on it."""
        from PIL import Image
        if not self.page or self.dialog:
            raise Trouble("no page to look at" if not self.page else f"a question box is open ({self.dialog}): ok or cancel first")
        v = self._items()
        im = Image.open(io.BytesIO(base64.b64decode(self.page.call("Page.captureScreenshot", format="jpeg", quality=88)["data"]))).convert("RGB")
        w, h = self._js("[innerWidth,innerHeight]")
        k = (im.width / w, im.height / h)
        return jpeg(im, [(o["id"], o["x"] * k[0], o["vy"] * k[1], (o["x"] + o["w"]) * k[0], (o["vy"] + o["hh"]) * k[1]) for o in v["items"] if o["on"]], box)

    def tidy(self) -> int:
        """After a request: close the tabs DeepDive opened except the one with the answer. The user's tabs, and tabs with unsent writing, stay."""
        if self.page and self.dialog:
            try:
                self.page.call("Page.handleJavaScriptDialog", wait=5, accept=False)
            except RuntimeError:
                pass
            self.dialog = ""
        n = 0
        if not self.page:
            return 0
        for t in self._tabs():
            if t["id"] not in self.mine or t["id"] == self.tab:
                continue
            try:
                p = cdp.Page.at(t["webSocketDebuggerUrl"])
                try:
                    writing = p.call("Runtime.evaluate", wait=4, expression=WRITING, returnByValue=True)["result"].get("value")
                finally:
                    p.close()
                if writing is False:
                    self._http(f"/json/close/{t['id']}")
                    n += 1
            except Exception:  # noqa: BLE001 a tab that could not be checked is left open
                pass
        return n

    def quit(self) -> None:
        try:
            self.page.call("Browser.close")
        except Exception:  # noqa: BLE001
            pass
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.page = self.proc = None


def pages(t: str, name: str, rest: str = "") -> str:
    """A long text that was taken, page by page (read {A} 2) or only around some words (read {A} words)."""
    rest = unquote(rest.strip())
    if rest and not rest.isdigit():
        at = [x.start() for x in re.finditer(re.escape(rest), t, re.I)]
        if not at:
            return f"'{rest}' is not in {{{name}}} ({len(t)} characters)"
        first = [x for x in at if not t[t.rfind("\n", 0, x) + 1:x].strip()]  # at the start of a line it is often the heading
        out, seen = [], []
        for x in first + [x for x in at if x not in first]:
            if len(out) < 4 and not any(a <= x < b for a, b in seen):
                a = max(0, x - 120)
                seen.append((a, x + 1600))
                out.append(f"--- page {x // 8000 + 1}\n" + t[a:x + 1600])
        return f"{len(out)} of {len(at)} places with '{rest}' in {{{name}}}\n" + "\n".join(out)
    k, n = int(rest or 1), max(1, -(-len(t) // 8000))
    if not 1 <= k <= n:
        raise Trouble(f"{{{name}}} has {n} pages")
    return f"{{{name}}} page {k}/{n} ({len(t)} characters)" + (f". Go on with read {{{name}}} {k + 1}" if k < n else ". That is all of it") + "\n" + t[(k - 1) * 8000:k * 8000]


def jpeg(im, marks: list, box=(), most: int = 1300) -> bytes:
    """Draws the numbers on the picture and makes it small enough. box: four numbers 0..1000, only that part, enlarged."""
    from PIL import Image, ImageDraw, ImageFont
    if box:
        if len(box) != 4 or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000):
            raise Trouble("write: look, or look x0 y0 x1 y1 (0 to 1000, top left first)")
        a, b, c, d = box[0] * im.width // 1000, box[1] * im.height // 1000, max(1, box[2] * im.width // 1000), max(1, box[3] * im.height // 1000)
        im = im.crop((a, b, max(c, a + 1), max(d, b + 1)))
        marks = [(n, x - a, y - b, x2 - a, y2 - b) for n, x, y, x2, y2 in marks if a <= (x + x2) / 2 <= c and b <= (y + y2) / 2 <= d]
    k = min(3.0 if box else 1.0, most / max(im.size))
    if k != 1:
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    d, f = ImageDraw.Draw(im), ImageFont.load_default(12)
    for n, x, y, x2, y2 in marks[:120]:
        x, y, x2, y2 = (v * k for v in (x, y, x2, y2))
        if x2 - x < 4 or y2 - y < 4:
            continue
        w = d.textlength(str(n), font=f) + 4
        d.rectangle([x, y, x2, y2], outline=(220, 30, 90))
        y0 = max(0, y - 13) if y2 - y < 30 else y
        d.rectangle([x, y0, x + w, y0 + 13], fill=(220, 30, 90))
        d.text((x + 2, y0), str(n), fill="white", font=f)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=82)
    return b.getvalue()
