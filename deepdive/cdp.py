"""Mouse and keyboard inside DeepDive's own browser, through Chrome's DevTools channel.

The cursor, keyboard, front window and clipboard of Windows are not used, so it may be covered and the user can go on working.
Chrome only opens this channel for a profile of its own, never for the browser the user normally works in.
It listens on this computer only, on a port Chrome picks anew each time."""

from __future__ import annotations

import json
import time

KEYS = {"enter": ("Enter", 13, "\r"), "tab": ("Tab", 9, ""), "esc": ("Escape", 27, ""), "escape": ("Escape", 27, ""),
        "delete": ("Delete", 46, ""), "backspace": ("Backspace", 8, ""), "home": ("Home", 36, ""), "end": ("End", 35, ""),
        "left": ("ArrowLeft", 37, ""), "up": ("ArrowUp", 38, ""), "right": ("ArrowRight", 39, ""), "down": ("ArrowDown", 40, ""),
        "pageup": ("PageUp", 33, ""), "pagedown": ("PageDown", 34, ""), "space": (" ", 32, " ")}
MODS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 8}
FLAGS = ["--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check", "--disable-features=CalculateNativeWinOcclusion"]


class Page:
    box = False  # an alert is open: Chrome answers nothing else meanwhile
    on_event = None  # called with what Chrome reports by itself

    @classmethod
    def at(cls, ws_url: str) -> "Page":
        """Attach to a tab."""
        import websocket

        p = cls.__new__(cls)
        p.ws, p.n, p.clip = websocket.create_connection(ws_url, timeout=20, suppress_origin=True), 0, ""
        try:
            p.call("Emulation.setFocusEmulationEnabled", wait=8, enabled=True)
        except RuntimeError:
            p.close()
            raise
        return p

    def call(self, method: str, wait: float = 15, **params) -> dict:
        if method == "Page.handleJavaScriptDialog":
            self.box = False
        elif self.box:  # asking would only wait for the time limit
            return {"result": {}}
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        import websocket

        end = time.time() + wait
        while True:
            try:
                self.ws.settimeout(max(0.05, end - time.time()))
                m = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                raise RuntimeError(f"no answer for {wait:.0f} s ({method.split('.')[-1]})") from None
            except (websocket.WebSocketConnectionClosedException, OSError):
                raise RuntimeError("the tab is closed") from None
            if m.get("method") == "Page.javascriptDialogOpening":
                self.box = True
            elif m.get("method") == "Page.javascriptDialogClosed":
                self.box = False
            if "method" in m and self.on_event:
                self.on_event(m)
                if m["method"] == "Page.javascriptDialogOpening" and method != "Page.handleJavaScriptDialog":
                    return {"result": {}}  # the answer only comes when the box is closed
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error'].get('message')}")
                return m["result"]

    def _mouse(self, kind: str, x, y, button="none", held=0, times=0):
        self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, buttons=held, clickCount=times)

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        held = {"left": 1, "right": 2, "middle": 4}[button]
        self._mouse("mouseMoved", x, y)
        for i in range(1, times + 1):
            self._mouse("mousePressed", x, y, button, held, i)
            self._mouse("mouseReleased", x, y, button, 0, i)

    def drag(self, x1, y1, x2, y2, steps: int = 12) -> None:
        self._mouse("mouseMoved", x1, y1)
        self._mouse("mousePressed", x1, y1, "left", 1, 1)
        for i in range(1, steps + 1):
            self._mouse("mouseMoved", x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps, "left", 1)
        self._mouse("mouseReleased", x2, y2, "left", 0, 1)

    def scroll(self, x, y, dy: float) -> None:
        self.call("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=dy)

    def type(self, text: str) -> bool:
        """Puts text in and reads it back. False: no field, or it did not go in."""
        end = time.time() + 1
        while (was := self.js(FIELD)) is None and time.time() < end:
            time.sleep(0.02)
        self.call("Input.insertText", text=text)
        end = time.time() + 0.5
        while was is not None and (now := self.js(FIELD)) == was and time.time() < end:
            time.sleep(0.02)
        return was is not None and (now != was or not text)

    def press(self, combo: str) -> None:
        *mods, k = [p.strip().lower() for p in combo.split("+") if p.strip()]
        m = sum(MODS[x] for x in mods)
        if m == 2 and k in ("c", "x", "v"):  # a clipboard of its own: the user's stays as it is
            if k == "v":
                self.type(self.clip)
                return None
            self.clip = self.js(SELECTED) or self.clip
            return self.press("delete") if k == "x" else None
        key, vk, text = KEYS.get(k) or (k.upper() if m & 8 else k, ord(k.upper()), k.upper() if m & 8 else k)
        if m & 3:
            text = ""
        a = dict(key=key, code=key if len(key) > 1 else "Space" if key == " " else ("Digit" if k.isdigit() else "Key") + k.upper(),
                 windowsVirtualKeyCode=vk, modifiers=m)
        self.call("Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", text=text, **a)
        self.call("Input.dispatchKeyEvent", type="keyUp", **a)

    def js(self, code: str):
        return self.call("Runtime.evaluate", expression=code, returnByValue=True)["result"].get("value")

    def close(self) -> None:
        self.ws.close()


SELECTED = """(()=>{const e=document.activeElement;
return e&&e.selectionStart!=null&&e.selectionEnd>e.selectionStart?e.value.slice(e.selectionStart,e.selectionEnd):String(getSelection())})()"""
FIELD = """(()=>{const e=document.activeElement;if(!e)return null;
if(e.isContentEditable)return e.innerText+'|'+getSelection().anchorOffset;
return e.selectionStart!==undefined&&'value' in e?e.value+'|'+e.selectionStart:null})()"""
