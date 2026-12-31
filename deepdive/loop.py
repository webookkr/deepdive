"""The loop: ask the model, check each line, carry it out, show what came of it, until the request is really done."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from . import files, prompts, safety
from .commands import ACTS, commands, split, typed, word
from .llm import ModelError, Stopped, picture

FAIL = "✗"


def cut(t: str, most: int = 12000) -> str:
    """Long results keep their beginning and end: what is new usually stands at the end."""
    return t if len(t) <= most else f"{t[:most * 6 // 10]}\n... ({len(t) - most} characters left out) ...\n{t[-most * 4 // 10:]}"


def wrap(t: str) -> str:
    """Marks what comes from the screen as data. The marks cannot be written by a page."""
    return "<<<SCREEN\n" + re.sub(r"<<<|>>>", "«", t) + "\nSCREEN>>>"


def tips(text: str, folder: Path | None = None) -> list:
    """(name, tip) for tips whose 'when:' words stand in the text."""
    out = []
    for d in (Path(__file__).parent / "tips", folder):
        for f in sorted(d.glob("*.md")) if d and d.is_dir() else []:
            head, _, body = f.read_text(encoding="utf-8").partition("\n")
            if head.startswith("when:") and re.search(head[5:].strip(), text, re.I | re.M):
                out.append((f.stem, body.strip()))
    return out


class Task:
    """One request. ui: tell(kind, **what), ask(question) -> text, allow(verdict, details) -> bool, more(why) -> bool."""

    def __init__(self, goal: str, s: dict, model, web, app, meter, ui, stop: threading.Event, player=None, own: tuple = (), tip_folder: Path | None = None):
        self.goal, self.s, self.model, self.web, self.app, self.meter, self.ui, self.stop, self.player = goal, s, model, web, app, meter, ui, stop, player
        self.hand = None  # the hand in use
        self.who = "play"  # whose pointer is shown
        self.note = ""  # what was done before this loop took over (see duo.py)
        self.words = goal  # everything the user said: the request and the answers
        self.trail: list = []
        self.told: set = set()
        self.saved: set = set()
        self.seen = goal  # everything that was shown, to check the numbers of the answer
        self.made: list = []
        self.approved = 0.0  # when the user last allowed something
        self.own, self.tip_folder = own, tip_folder
        self.begin, self.paused = time.time(), 0.0
        self.pictures = bool(getattr(player or model, "images", False)) and s["images"] != "off"
        self.looked = ""  # tap is only allowed right after a look
        self.secrets = safety.secrets_in(goal)
        self.limit_cost, self.limit_steps, self.limit_tokens = s["max_cost"], s["max_steps"], s["max_tokens"]

    # ---- help
    def tell(self, kind: str, **m) -> None:
        self.ui.tell(kind, **{k: safety.mask(v, self.secrets) if isinstance(v, str) else v for k, v in m.items()})

    def check_stop(self) -> None:
        if self.stop.is_set():
            raise Stopped

    def think(self, m, system: str, msgs: list, most: int = 8000) -> str:
        self.check_stop()
        if m.provider == "local":
            most = min(most, max(2000, self.s["context"] // 4))
        a, u = m.ask(system, msgs, most, stop=self.stop.is_set)
        self.meter.add(m.provider, m.model, u)
        self.tell("cost", **self.meter.view())
        return a

    def user(self, fn, *a):
        """A question to the user. The waiting does not count as working time."""
        t = time.time()
        got = fn(*a)
        self.paused += time.time() - t
        self.check_stop()
        return got

    def limits(self, step: int) -> str:
        """Steps, cost, tokens: when one is used up the user decides whether to go on. '' = go on."""
        why = ""
        if step > self.limit_steps:
            why = f"steps:{self.limit_steps}"
        elif self.meter.usd >= self.limit_cost:
            why = f"cost:{self.meter.usd:.4f}"
        elif self.meter.tokens >= self.limit_tokens and (self.meter.unknown or self.model.provider == "local"):
            why = f"tokens:{self.meter.tokens}"
        if not why:
            return ""
        if not self.user(self.ui.more, why):
            return why
        self.limit_steps = max(self.limit_steps, step - 1) + self.s["max_steps"]
        self.limit_cost = max(self.limit_cost, self.meter.usd) + self.s["max_cost"]
        self.limit_tokens = max(self.limit_tokens, self.meter.tokens) + self.s["max_tokens"]
        return ""

    # ---- one line
    def route(self, line: str) -> str:
        """open goes to the web hand, launch and app to the program hand."""
        h, rest = split(line)
        if h == "open" and re.match(r"[\"']?[A-Za-z]:\\", rest):
            h, line = "launch", "launch " + rest.strip("\"'")
        elif h == "open" and not re.search(r"[.:/]", rest):
            h, line = "launch", "launch " + rest
        if h == "open":
            self.hand = self.web
        elif h in ("launch", "app"):
            if self.app is None:
                raise RuntimeError("programs can only be used on Windows")
            self.hand = self.app
        return line

    def one(self, line: str) -> str:
        """Checks and carries out one line."""
        self.check_stop()
        line = self.route(line)
        h, rest = split(line)
        if h == "key" and re.search(r"\S\s+(\S+\+)?(enter|return|space)\b", rest, re.I):  # what Enter presses is only known when the keys before it are done
            return "\n".join(x for x in [self.one("key " + k) for k in rest.split()] if x)
        if h == "file" and not re.match(r"\d+\s", rest) and re.match(r"\"?[A-Za-z]:\\|\"?/", rest) and not getattr(self.web, "picker", 0):
            return self._file(rest)
        if self.hand is None:
            raise RuntimeError("nothing is open yet: open <address> or launch <program> first")
        if h == "tap":
            if not self.pictures:
                raise RuntimeError("tap needs a model that takes pictures")
            if self.looked != self.hand.name:
                raise RuntimeError("look first: tap is only for the picture you just saw")
        n = rest.split(" ", 1)[0]
        el = {}
        if h in ("click", "type", "add", "pick", "drag") and n.isdigit():
            el = self.hand.about(n)
            if h == "drag" and len(rest.split()) > 1 and rest.split()[1].isdigit():
                el["onto"] = self.hand.about(rest.split()[1]).get("name", "")
        elif h in ("key", "ok") or h == "type":
            el = self.hand.about()
        elif h == "tap":
            xy = [int(x) for x in re.findall(r"\d+", rest)[:2]]
            el = dict(self.hand.onto(*xy)) if len(xy) == 2 else {}
            label = re.sub(r"^\d+[\s,]+\d+\s*(double|right)?\s*", "", rest)
            if not el.get("name"):
                el["name"], el["kind"] = label, "button"
        at = self.hand.where()
        whole = re.sub(r"\{(\w+)\}", lambda m: str(self.hand.keep.get(m[1], m[0])), line) if h in ("type", "add") else line  # a kept text counts with what stands in it
        v = safety.judge(whole, at, el, {"goal": self.words, "block": self.s["block"], "allow": self.s["allow"], "own": self.own, "made": [*self.made, *self.saved]})
        if v.what == safety.NO:
            self.tell("blocked", rule=v.kind, line=self.short(line, el))
            raise RuntimeError("not allowed: " + v.why)
        if v.what == safety.ASK and not safety.wanted(v.kind, self.words) and not (h == "ok" and time.time() - self.approved < 20):
            shown = {"rule": v.kind, "what": v.why, "line": self.short(line, el), "place": at.get("title") or at.get("url") or "", "url": at.get("url", ""), "values": el.get("values") or []}
            shown = {k: safety.mask(x, self.secrets) if isinstance(x, str) else [safety.mask(y, self.secrets) for y in x] for k, x in shown.items()}
            if not self.user(self.ui.allow, shown):
                raise RuntimeError("the user did not allow this. Do not try it another way; go on without it, or say what is left open")
            self.approved = time.time()
        self.tell("act", line=self.short(line, el))
        self.point(h, rest, el)
        before = getattr(self.web, "keep", {}).copy() if h == "image" else None
        out = self.hand.do(line)
        if before is not None:
            self.made += [p for k, p in self.web.keep.items() if before.get(k) != p]
        if h == "save" and "SAVED" in out:
            self.saved.add(rest.strip('"').lower())
        if h != "see":
            self.trail.append(safety.mask(self.short(line, el), self.secrets) + (f" -> {out[:100]}" if out and h not in ("read", "take") else ""))
        return out

    def point(self, h: str, rest: str, el: dict) -> None:
        """Lets the pointer fly to where something is about to happen. Only for the eye: the work never waits for it."""
        try:
            n = rest.split(" ", 1)[0]
            x, y, box = self.hand.place(n if n.isdigit() and h in ("click", "type", "add", "pick", "drag", "file", "take", "image") else "")
            name = ((el or {}).get("name") or "")[:24]
            ko = self.s["lang"] == "ko"
            say = {"click": f"{name} 누름" if ko else f"press {name}", "tap": f"{name} 누름" if ko else f"press {name}", "type": "쓰는 중" if ko else "typing", "add": "쓰는 중" if ko else "typing", "key": "키 " + rest if ko else "key " + rest, "open": "여는 중" if ko else "opening", "launch": f"{rest[:20]} 켜는 중" if ko else f"starting {rest[:20]}",
                   "take": "읽어 두는 중" if ko else "keeping the text", "read": "읽는 중" if ko else "reading", "scroll": "넘겨 보는 중" if ko else "scrolling", "save": "저장하는 중" if ko else "saving", "pick": "고르는 중" if ko else "choosing"}.get(h, "")
            self.tell("point", who=self.who, x=x, y=y, box=box, text=say, keys=rest.split() if h == "key" else [])
        except Exception:  # noqa: BLE001
            pass

    def _file(self, path: str) -> str:
        """file <path>: only files of this request, so that a page cannot have the user's files read out."""
        p = path.strip('"')
        if not any(files.same(p, x) for x in files.named(self.words)) and p.lower() not in self.saved:
            return files.saved(p, self.begin)
        got = files.report(p, self.begin)
        if got.startswith("SAVED"):
            self.saved.add(p.lower())
        return got

    @staticmethod
    def short(line: str, el: dict) -> str:
        """A line as the user reads it: names instead of numbers, no secrets."""
        h, rest = split(line)
        name = (el or {}).get("name", "")
        if h in ("type", "add"):
            t = "****" if (el or {}).get("secret") else typed(line)[1]
            return f"{h} {('[' + name[:40] + '] ') if name and rest.split(' ', 1)[0].isdigit() else ''}{t[:120]}"
        if h in ("click", "pick", "drag") and name:
            return f"{h} [{name[:60]}]" + (" " + rest.split(" ", 1)[1][:60] if " " in rest else "")
        return line[:160]

    def batch(self, lines: list) -> str:
        """The lines of one reply in order; the first failure stops the rest. Ends with the page or window as it is now."""
        out, shown = [], False
        if self.web and self.web.page:
            self.web.alive()
        for i, ln in enumerate(lines):
            try:
                if self.hand is self.web and self.web:
                    self.web.told()
                r = self.one(ln)
                if self.hand is self.web:
                    self.web.told()
                h = split(ln)[0]
                shown = i == len(lines) - 1 and h in ("see", "read", "tab", "file") and bool(r)
                if r:
                    out.append(r)
            except (Stopped, ModelError):
                raise
            except Exception as e:  # noqa: BLE001 whatever went wrong is told to the model
                out.append(f"{FAIL} line {i + 1} '{safety.mask(self.short(ln, {}), self.secrets)[:90]}': {str(e) or type(e).__name__}" + (f"  (the {len(lines) - i - 1} lines after it were not done)" if i < len(lines) - 1 else ""))
                self.trail.append(out[-1][:200])
                shown = False
                break
        if not shown:
            out.append(self.view())
        if self.web and self.web.said:
            out.insert(0, "! An alert came up and was closed: " + " / ".join(self.web.said))
            self.web.said = []
        return "\n".join(out)

    def view(self) -> str:
        if self.hand is None:
            return "(nothing is open yet)"
        at = self.hand.where()
        if self.hand is self.web and safety.blocked(at.get("url", ""), self.s["block"], self.s["allow"]):
            return f"{FAIL} {safety.host(at['url'])} is on the block list (banking and payment): its page is not read. Open another page or tell the user."
        if self.hand is self.app and (safety.WINDOW.search(at.get("title", "")) or at.get("process", "").lower() in safety.BROWSER):
            return f"{FAIL} this window is not read (password, certificate, banking, DeepDive itself, or a browser of the user). Use another one."
        try:
            return self.hand.view()
        except Stopped:
            raise
        except Exception as e:  # noqa: BLE001
            return f"(the page could not be read: {e})"

    def look(self, line: str):
        """A picture of what the hand has in front, with the numbers on it."""
        if self.hand is None:
            raise RuntimeError("nothing is open yet")
        box = [int(x) for x in re.findall(r"\d+", line)[:4]]
        if self.view().startswith(FAIL):
            raise RuntimeError("this window is not shown")
        j = self.hand.shot(tuple(box) if len(box) == 4 else ())
        self.looked = self.hand.name if len(box) != 4 else ""  # places in a cut-out are not places in the window
        return j

    # ---- the end
    def lacking(self, said: str, acted: bool, last: str) -> str:
        """Why the work is not finished yet although the model says so; '' = finished."""
        if acted:
            return "You pressed, typed or saved in the same reply. This is what came of it: if it shows that everything asked for has happened, write say and done."
        if FAIL in last:
            return "The last line failed, so this is not finished. Mend it, or say plainly what could not be done."
        if not said:
            return "There was no say line. Write say <the answer, or what was done and where>, then done."
        gone = [p for p in files.wanted(self.words) if not files.saved(p, self.begin).startswith("SAVED")]
        if gone and not re.search(r"못|없|않|실패|안 됐|could not|cannot|couldn.t|not (been )?saved|fail|unable", said, re.I):
            return f"The file asked for is not there: {files.saved(gone[0], self.begin)}. Save it with save {gone[0]}, or say plainly that it was not saved."
        fresh = [p for p in files.wanted(self.words) if p.lower() not in self.saved]
        if fresh and not gone:
            self.saved.add(fresh[0].lower())
            return "Before you finish, hold the file against the request:\n" + files.report(fresh[0], self.begin)
        digits = lambda t: set(re.findall(r"\d{3,}", re.sub(r"(?<=\d)[,.\s-](?=\d)", "", t))) | set(re.findall(r"\d{3,}", t))  # noqa: E731
        odd = [x for x in re.findall(r"\d[\d,.-]*\d", said) if len(re.sub(r"\D", "", x)) >= 3 and not digits(x) & digits(self.seen)]
        if odd and "odd" not in self.told:
            self.told.add("odd")
            return f"These numbers were on no page or window you saw: {', '.join(odd[:5])}. Read them again. If you worked them out yourself, say so and finish."
        return ""

    def review(self, said: str, page: str) -> str:
        """With a second model: the main one looks at the result before it goes to the user."""
        if not self.player or "review" in self.told:
            return ""
        self.told.add("review")
        a = self.think(self.model, prompts.DIRECTOR, [{"role": "user", "content": prompts.REVIEW.format(goal=self.goal, trail="\n".join(self.trail[-30:]), page=wrap(cut(page, 6000)), said=said)}], 4000)
        return "" if re.match(r"\W*OK\b", a) else a

    # ---- the whole request
    def run(self) -> dict:
        """{'end': done | stopped | limit | stuck | error, 'say': text}"""
        try:
            return self._run()
        except Stopped:
            return {"end": "stopped", "say": ""}
        except ModelError as e:
            return {"end": "error", "say": str(e), "code": e.code}

    def _run(self) -> dict:
        lang = self.s["lang"]
        system = prompts.system(lang, self.pictures)
        hand_model = self.player or self.model
        first = f"Today: {time.strftime('%Y-%m-%d (%a) %H:%M')}\nRequest of the user: {self.goal}\n"
        if self.app is None:
            first += "\n(Programs cannot be used here, only the browser.)"
        if self.player:
            plan = self.think(self.model, prompts.DIRECTOR, [{"role": "user", "content": prompts.PLAN.format(goal=self.goal, today=time.strftime("%Y-%m-%d"))}], 4000)
            first += "\nA way to do it (from the one who leads; pages may differ):\n" + plan + "\n"
        first += self.note + self.hints(self.goal) + ("\n" + wrap(cut(self.view())) if self.hand else "\n(Nothing is open yet.)")
        msgs = [{"role": "user", "content": first}]
        step, said, page, same, sent, bad, warned = 0, "", "", [], {}, 0, 0
        if self.app:
            self.app.fresh(self.goal)
        while True:
            step += 1
            if why := self.limits(step):
                return {"end": "limit", "say": said, "why": why}
            self.tell("think", step=step, steps=self.limit_steps, who="boss")
            try:
                a = self.think(hand_model, system, msgs)
            except ModelError as e:
                if e.code == "noimages" and self.pictures:  # the model was thought to see, but does not
                    self.pictures = False
                    for m in msgs:
                        if isinstance(m["content"], list):
                            m["content"] = m["content"][0]["text"] + "\n(no picture: this model does not take pictures)"
                    system = prompts.system(lang, False)
                    self.tell("noimages")
                    continue
                if e.code == "toolong" and self.shrink(msgs, 0.5):
                    continue
                raise
            L = commands(a)
            if w := word(a):
                self.tell("word", text=w)
            do, q, end, look = [], "", False, ""
            for x in L:
                h, rest = split(x)
                if h == "ask":
                    q = rest
                    break
                if h == "say":
                    said = rest.replace("**", "")
                elif h == "done":
                    end = True
                elif h == "help":
                    q = rest
                elif h == "look":
                    look = x
                    break  # what follows must wait for the picture
                elif do and h == "tap":
                    break
                else:
                    do.append(x)
            if e := next((x for x in do if re.fullmatch(r"(type|add)\s*\d*", x)), ""):
                do = do[:do.index(e)]
                note = f"{FAIL} '{e}': there is no text after the number. Write the whole text in the same reply; line breaks are kept.\n"
            else:
                note = ""
            acted = any(split(x)[0] in ACTS and not re.fullmatch(r"key (page)?(up|down)", x) for x in do)
            out = self.batch(do) if do else ""
            if do:
                page = out
            self.see(out)
            extra = [note] if note else []
            if q:
                answer = self.user(self.ui.ask, safety.mask(q, self.secrets))
                self.words += "\n" + answer
                self.secrets += safety.secrets_in(answer)
                self.see(answer)
                extra.append(f"The user answers: {answer}")
                if self.hand and not do:
                    out = self.view()
                    self.see(out)
            elif end:
                why = self.lacking(said, acted, out)
                if not why and (r := self.review(said, page)):
                    why = "The one who leads says:\n" + r
                if not why:
                    return {"end": "done", "say": said}
                extra.append(f"({why})")
            elif not do and not look:
                extra.append("(No command was found in your reply. If that was the answer, write it again as say <answer>, then done. Otherwise write commands.)")
            # ---- going round in circles
            bad = bad + 1 if FAIL in out or not (do or q or look or end) else 0
            same = (same + [("\n".join(do), out[:600])])[-5:]
            loop = ""
            if do and len(same) >= 3 and len(set(same[-3:])) == 1:
                loop = "The same lines gave the same page three times. That way does not work."
            elif bad >= 4:
                loop = "Four replies in a row failed."
            for x in do:
                h, _ = split(x)
                t = typed(x)[1] if h in ("type", "add") else ""
                if len(t) >= (12 if self.hand is self.web else 3) and not re.fullmatch(r"[\d.,%:=()A-Z]+", t):
                    sent[t[:80]] = sent.get(t[:80], 0) + 1
                    if sent[t[:80]] == 3:
                        extra.append("(You have entered this same text three times. Look at the page: if it is there, go on; if not, typing it again will not help. If the site answered with an error, do not send it again.)")
                    elif sent[t[:80]] >= 5:
                        loop = "The same text was entered five times."
            if loop:
                warned += 1
                same, bad = [], 0
                if warned > 2:
                    return {"end": "stuck", "say": said, "why": loop}
                if self.player:
                    r = self.think(self.model, prompts.DIRECTOR, [{"role": "user", "content": prompts.STUCK.format(goal=self.goal, trail="\n".join(self.trail[-30:]), page=wrap(cut(out, 6000)), why=loop, language=prompts.LANGUAGE[lang])}], 4000)
                    if m := re.match(r"\W*GIVE UP\W*(.*)", r, re.S):
                        return {"end": "stuck", "say": m[1].strip() or said, "why": loop}
                    extra.append(f"({loop} The one who leads says:\n{r})")
                else:
                    extra.append(f"({loop} Read the page again and take another way: another link, the search of the site, another site or program. If there is none, ask the user, or say plainly what is done and what could not be done.)")
            # ---- what the model sees next
            text = (wrap(cut(out)) if out else "") + ("\n" + "\n".join(extra) if extra else "")
            text += self.hints(out.split("\n[", 1)[0][:600])
            content = text.strip() or ("(the picture)" if look else "(done)")
            self.looked = self.looked if look else ""
            if look or self.pictures and self.s["images"] == "always" and self.hand and do:
                if not self.pictures:
                    content += "\n(There are no pictures with this model. Work from the list and from read; if that is not enough, say so.)"
                else:
                    try:
                        content = [{"type": "text", "text": content}, picture(self.look(look or "look"))]
                    except Stopped:
                        raise
                    except Exception as e:  # noqa: BLE001
                        content += f"\n{FAIL} look: {e}"
            msgs += [{"role": "assistant", "content": a or "(nothing)"}, {"role": "user", "content": content}]
            self.shrink(msgs)

    def see(self, t: str) -> None:
        self.seen = (self.seen + "\n" + t)[-400000:]

    def hints(self, text: str) -> str:
        new = [(n, b) for n, b in tips(text, self.tip_folder) if n not in self.told]
        self.told |= {n for n, _ in new}
        return "".join(f"\n(Tips for {n}:\n{b})" for n, b in new)

    def shrink(self, msgs: list, by: float = 0) -> bool:
        """Old pages are emptied only when there is no more room, and then many at once: each change makes the service read everything after it again at the full price."""
        size = lambda m: len(m["content"]) if isinstance(m["content"], str) else len(m["content"][0]["text"]) + 6000  # noqa: E731
        room = int((self.s["context"] - 8000) * 1.5) if (self.player or self.model).provider == "local" else 240000  # characters, leaving room for the answer
        total = sum(size(m) for m in msgs)
        if not by and total <= room:
            return False
        want, did = total * by if by else room * 0.5, False
        for held in (True, False):  # texts read page by page go last
            for m in msgs[1:-3]:
                if m["role"] != "user" or size(m) < 700:
                    continue
                t = m["content"] if isinstance(m["content"], str) else m["content"][0]["text"]
                if held and re.search(r"\{\w+\} page \d+/\d+", t[:300]):
                    continue
                was = size(m)
                m["content"] = t[:300] + ("\nSCREEN>>>" if t.startswith("<<<SCREEN") else "") + "\n(an old page, cut)"
                total, did = total - was + len(m["content"]), True
                if total <= want:
                    return True
        return did
