"""Reading the model's answer: a '# ...' line for the user, then one command per line."""
from __future__ import annotations

import re

VERBS = ("open", "launch", "app", "click", "type", "add", "pick", "key", "scroll", "drag", "file", "save", "back", "tab", "close", "ok", "cancel", "wait", "take", "image", "see", "read", "look", "tap", "ask", "say", "done", "help")
VERB = "(?:" + "|".join(VERBS) + ")"
SHAPE = re.compile(rf"{VERB}(?:\s+[\d{{]|\s*$|\s+(?:still|enter|as|https?:|ctrl|double|right))", re.I)


def commands(a: str) -> list:
    """Command lines only. Kept: a long text written over several lines, and a command stuck to the end of a sentence."""
    out: list = []
    for raw in re.sub(r"^\s*```\w*\s*$", "", a, flags=re.M).splitlines():
        x = raw.strip()
        if out and re.match(r"(type|add)\s+\d+\s+\S", out[-1], re.I) and x and not x.startswith("# ") and not SHAPE.match(x) and not re.match(r"(say|ask|open|wait|key|launch|app|save|file|pick)\s", x, re.I):
            out[-1] += "\\n" + x.strip("`")
            continue
        x = x.lstrip("-•* ").strip("`").strip()
        if x.startswith("#"):
            x = re.sub(r"^#[^\n]*?(?<=[.!?…요다])(?=" + VERB + r"\s)", "", x)  # "# Opening the page.open www..."
            if x.startswith("#"):
                continue
        m = re.match(rf"{VERB}(?:\s|$)", x, re.I) or re.search(rf"(?<=[.!?…요다])\s*({VERB}(?:\s+\S.*|$))", x)
        if m:
            c = x if not m.lastindex else m[1]
            h, _, t = c.partition(" ")
            out.append((h.lower() + " " + t.strip()).strip())
        elif out and x and out[-1].startswith(("say ", "ask ")):
            out[-1] += "\n" + x
    return out


def word(a: str) -> str:
    """The short line for the user: what is being done now."""
    m = re.search(r"^\s*#+\s*([^\n#]{1,80})", a, re.M)
    if not m:
        return ""
    t = re.split(rf"(?<=[가-힣.!?…])\s*(?={VERB}\s+[\d{{])", m[1], maxsplit=1, flags=re.I)[0]
    return re.sub(r"\s*\b(?:say|done)\s*$", "", t).strip()


def split(line: str) -> tuple:
    h, _, t = line.strip().partition(" ")
    return h.lower(), t.strip()


def unquote(t: str) -> str:
    return t[1:-1] if len(t) > 1 and t[0] == t[-1] == '"' else t


def lines_of(text: str) -> str:
    """The two characters \\n become a line break, but not inside a path such as D:\\desk\\night."""
    if re.fullmatch(r"[A-Za-z]:\\[^:\"<>|*?]*\.\w{1,5}", text):
        return text
    return re.sub(r"[A-Za-z]:\\[^\s\"<>|*?]*|\\\\[^\s\"<>|*?]+|\\n", lambda m: "\n" if m[0] == "\\n" else m[0], text)


def typed(line: str) -> tuple:
    """(number or '', text) of a type / add line."""
    h, t = split(line)
    n, _, rest = t.partition(" ")
    return (n, unquote(rest.strip())) if n.isdigit() else ("", unquote(t))


ACTS = {"click", "type", "add", "pick", "key", "drag", "file", "save", "ok", "tap", "close"}  # after these the screen must be seen before "done"
