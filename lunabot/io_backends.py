"""How the bot sees and touches the game.

BrowserIO : the bot opens its own Chrome window (Playwright) and talks to the game tab
            through DevTools. Works while that window is minimized or behind other windows.
WindowIO  : reads the real screen and sends real keystrokes; the game window must be in front.
"""
import base64
import time

import logging

import cv2
import numpy as np

from .config import ROOT

log = logging.getLogger("lunabot")

# keep the game rendering at full speed while minimized / hidden behind other windows
BROWSER_FLAGS = [
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling",
]

_MODS = {"c": "ctrl", "ctrl": "ctrl", "control": "ctrl", "a": "alt", "alt": "alt", "s": "shift", "shift": "shift"}


def parse_key(key):
    """'C+9' -> (['ctrl'], '9');  'tab' -> ([], 'tab')"""
    parts = str(key).lower().replace(" ", "").split("+")
    return [_MODS[p] for p in parts[:-1]], parts[-1]


class BrowserIO:
    kind = "browser"
    _PW_MODS = {"ctrl": "Control", "alt": "Alt", "shift": "Shift"}
    _PW_KEYS = {"tab": "Tab", "esc": "Escape", "escape": "Escape", "enter": "Enter", "space": " ",
                "backspace": "Backspace", "insert": "Insert", "delete": "Delete", "home": "Home", "end": "End"}

    GUESS_INSETS = (7, 30)

    def __init__(self, cfg, embed=None):
        self.bcfg = cfg["browser"]
        self.pw = self.ctx = self.page = self.cdp = None
        self.window_id = None
        self.embed = embed          # (host window handle, width, height): show the game inside the app
        self.hwnd = None            # Chrome's window once embedded
        self.insets = (0, 0)        # Chrome's own frame (side, top), pushed outside the host
        self.box = None             # (left, top, w, h, game_w, game_h): game picture scaled inside the page
        self.crashed = False        # Chrome showed "Aw, Snap!" (usually out of memory)
        self.closed_why = ""        # what closed the game: the Chrome window or only the game tab

    # ----- lifecycle -----
    def open(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        from . import instance
        common = dict(channel=self.bcfg.get("channel", "chrome"), headless=False, chromium_sandbox=True,
                      ignore_default_args=["--enable-automation"])
        # own profile per copy of the app (#1 = browser-profile, #2 = browser-profile-2, ...)
        profile = str(instance.prepare_profile(self.bcfg.get("profile_dir", "browser-profile")))
        if self.embed:
            # app window (no tabs / address bar), page = window size, 1 CSS px = 1 screen px
            # window = page + Chrome's own frame (usually 7 px sides, 30 px top): the game takes the page's size
            # as it starts and keeps it, so it must start at the full game area
            _, w, h = self.embed
            side, top = self.GUESS_INSETS
            self.ctx = self.pw.chromium.launch_persistent_context(
                profile, no_viewport=True,
                args=BROWSER_FLAGS + [f"--app={self.bcfg['url']}", "--force-device-scale-factor=1",
                                      f"--window-size={w + 2 * side},{h + top + side}"], **common)
        else:
            w, h = self.bcfg.get("viewport", [1600, 900])
            self.ctx = self.pw.chromium.launch_persistent_context(
                profile,
                args=BROWSER_FLAGS + [f"--window-size={w + 20},{h + 140}"],
                viewport={"width": w, "height": h}, **common)
        self.ctx.on("close", lambda *_: (log.warning("Browser bot ditutup."), setattr(self, "page", None),
                                         setattr(self, "closed_why", self.closed_why or "Chrome game ditutup")))
        for _ in range(50):                     # the app window's page may appear a moment later
            if any("odysseyluna" in p.url for p in self.ctx.pages) or not self.embed:
                break
            time.sleep(0.1)
        pages = [p for p in self.ctx.pages if "odysseyluna" in p.url]
        self.page = pages[0] if pages else (self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page())
        if "odysseyluna" not in self.page.url:
            self.page.goto(self.bcfg["url"])
        self.page.on("close", lambda *_: (log.warning("Tab game tertutup."),
                                          setattr(self, "closed_why", self.closed_why or "Tab game ditutup")))
        self.page.on("crash", lambda *_: self._on_crash())
        self.cdp = self.ctx.new_cdp_session(self.page)
        self.window_id = self.cdp.send("Browser.getWindowForTarget")["windowId"]
        if self.embed:
            try:
                self._embed()
            except Exception:
                if not self.crashed:
                    raise
                log.warning("Game crash saat dibuka -> muat ulang lalu tampilkan di aplikasi lagi.")
                time.sleep(3)
                self.reload_game()
                self._embed()

    def _on_crash(self):
        self.crashed = True
        log.warning("Game crash di Chrome (\"Aw, Snap!\", biasanya memori Windows penuh).")

    def reload_game(self):
        """Load the game again after a crash (the window stays where it is)."""
        self.crashed = False
        self.box = None
        self.page.goto(self.bcfg["url"], wait_until="domcontentloaded", timeout=60000)

    def _embed(self):
        from . import embed
        host, w, h = self.embed
        title = self.page.title()
        tag = f"LUNABOT-{id(self)}-{int(time.time())}"     # unique title to find this Chrome window
        self.page.evaluate("t => { document.title = t; }", tag)
        self.hwnd = embed.find_window(tag)
        self.page.evaluate("t => { document.title = t; }", title or "Odyssey Luna")
        if not self.hwnd:
            log.warning("Jendela Chrome tidak ketemu -> game tampil di jendela terpisah.")
            return
        embed.attach(self.hwnd, host)
        embed.place(self.hwnd, w, h)
        time.sleep(0.8)
        iw, ih = self.page.evaluate("() => [innerWidth, innerHeight]")
        side = max(0, (w - iw) // 2)
        self.insets = (side, max(0, h - ih - side))
        embed.place(self.hwnd, w, h, self.insets)
        log.info("Game tampil di dalam aplikasi (%dx%d).", w, h)
        self._match_game_size(w, h)

    def _match_game_size(self, w, h):
        """The PC game keeps the page size it started with. Started at another size (the window was still
        being fitted), its picture is scaled with bars: reload once (login screen) so it fills the area."""
        size = None
        end = time.time() + 20
        while time.time() < end:
            try:
                size = self.page.evaluate("() => window.lunaState && window.lunaState.size")
            except Exception:
                size = None
            if size:
                break
            time.sleep(0.3)
        if not size or (abs(size[0] - w) <= 2 and abs(size[1] - h) <= 2):
            return
        log.info("Game mulai di ukuran %dx%d, area %dx%d -> muat ulang sekali supaya pas.", size[0], size[1], w, h)
        try:
            self.page.reload(wait_until="domcontentloaded")
        except Exception as e:
            log.warning("Muat ulang gagal: %s", e)

    @property
    def embedded(self):
        from . import embed
        return bool(self.hwnd) and embed.alive(self.hwnd)

    def resize(self, w, h):
        """Host frame changed size (full screen, panel width): refit Chrome. Safe from the UI thread."""
        from . import embed
        if self.embedded:
            self.embed = (self.embed[0], w, h)
            embed.place(self.hwnd, w, h, self.insets)

    def close(self):
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            if self.pw:
                self.pw.stop()
            self.pw = self.ctx = self.page = self.cdp = None

    def alive(self) -> bool:
        return self.page is not None and not self.page.is_closed()

    def is_ready(self) -> bool:
        return self.alive()

    # ----- perception / input -----
    # where the game picture sits in the page and the game's own size. The PC game keeps the size it started
    # with: when the window changes size later, the page scales the picture to fit, with black bars.
    _BOX_JS = """() => { const c = document.getElementById('screen'); const s = window.lunaState && window.lunaState.size;
        if (!c || !s || !s[0] || !s[1]) return null; const r = c.getBoundingClientRect();
        return [r.left, r.top, r.width, r.height, s[0], s[1], devicePixelRatio || 1]; }"""

    def _game_picture(self, frame):
        """Frame -> the game picture at the game's own size, so HP/MP bars and the calibration stay where
        they were even when the window is resized after the game started."""
        try:
            b = self.page.evaluate(self._BOX_JS)
        except Exception:
            b = None
        if not b:
            self.box = None
            return frame
        left, top, w, h, gw, gh, dpr = b
        gw, gh = int(gw), int(gh)
        if abs(left) < 1 and abs(top) < 1 and abs(w - gw) < 1 and abs(h - gh) < 1:
            self.box = None                     # picture fills the page 1:1 -> nothing to do
            return frame
        fh, fw = frame.shape[:2]
        x0, y0 = max(0, int(round(left * dpr))), max(0, int(round(top * dpr)))
        x1, y1 = min(fw, int(round((left + w) * dpr))), min(fh, int(round((top + h) * dpr)))
        if x1 - x0 < 50 or y1 - y0 < 50:
            self.box = None
            return frame
        self.box = (left, top, w, h, gw, gh)
        crop = frame[y0:y1, x0:x1]
        return cv2.resize(crop, (gw, gh), interpolation=cv2.INTER_LINEAR) if crop.shape[1::-1] != (gw, gh) else crop

    _fast_png = True

    def grab(self) -> np.ndarray:
        # Chrome sometimes answers "Internal error" for a moment (busy GPU, window being restored): retry
        for attempt in range(6):
            try:
                # optimizeForSpeed: much faster PNG encoding (same pixels); older Chrome rejects it -> without
                opts = {"format": "png", "optimizeForSpeed": True} if self._fast_png else {"format": "png"}
                try:
                    data = self.cdp.send("Page.captureScreenshot", opts)["data"]
                except Exception:
                    if not self._fast_png:
                        raise
                    self._fast_png = False
                    data = self.cdp.send("Page.captureScreenshot", {"format": "png"})["data"]
                frame = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)
                return self._game_picture(frame)
            except Exception as e:
                if attempt == 5 or not self.alive():
                    raise
                if attempt == 0:
                    log.info("Screenshot gagal sesaat (%s) -> coba lagi", str(e).split(":")[-1].strip())
                time.sleep(0.3)

    _TYPING_JS = "() => { const a = document.activeElement; return !!a && a.id === 'text'; }"

    def typing_active(self) -> bool:
        """True when the game routes the keyboard into its hidden text box (a chat/input box has the
        game's focus): number/Ctrl keys are then typed as text instead of being skills."""
        try:
            return bool(self.page.evaluate(self._TYPING_JS))
        except Exception:
            return False

    def release_keys(self):
        """Tell the game every key is up (the page does the same when its window loses focus). Embedded in
        the app, Chrome never sees that: a Ctrl/Alt let go outside the game (Alt+Tab, clicking the bot panel)
        stayed held in the game, so typed keys and the bot's Ctrl+number keys did nothing."""
        try:
            self.page.evaluate("() => { window.dispatchEvent(new Event('blur')); }")
        except Exception:
            pass

    def focus_game(self):
        """Give the keyboard back to the game picture (same as the page does on a click)."""
        try:
            self.page.evaluate("() => { const c = document.getElementById('screen'); if (c) c.focus({preventScroll: true}); }")
        except Exception:
            pass

    def grab_preview(self) -> np.ndarray:
        """Faster JPEG grab for the live preview only (not used for detection).
        No clip/scale: a scaled capture makes Chrome briefly draw the game smaller (visible glitch)."""
        data = self.cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 60})["data"]
        return cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)

    def press(self, key):
        mods, main = parse_key(key)
        main = self._PW_KEYS.get(main, main.upper() if main.startswith("f") and main[1:].isdigit() else main)
        self.page.keyboard.press("+".join([self._PW_MODS[m] for m in mods] + [main]))

    def type_text(self, text):
        """Type characters into the game's focused box (login ID / password)."""
        self.page.keyboard.type(text, delay=35)

    def click(self, x, y):
        x, y = self._page_xy(x, y)
        self.page.mouse.click(x, y)

    def _page_xy(self, x, y):
        if self.box:                            # game pixels -> page pixels (picture scaled with bars)
            left, top, w, h, gw, gh = self.box
            x, y = left + x * w / gw, top + y * h / gh
        return int(x), int(y)

    def _no_context_menu(self):
        """A right-button drag must not open the browser's right-click menu over the game."""
        if getattr(self, "_ctx_off", None) is self.page:
            return
        js = "window.addEventListener('contextmenu', e => e.preventDefault(), true)"
        for fr in self.page.frames:
            try:
                fr.evaluate(js)
            except Exception:
                pass
        self._ctx_off = self.page

    def mouse_down(self, x, y, button="right"):
        if button == "right":
            self._no_context_menu()
        self.page.mouse.move(*self._page_xy(x, y))
        self.page.mouse.down(button=button)

    def mouse_move(self, x, y):
        self.page.mouse.move(*self._page_xy(x, y))

    def mouse_up(self, x, y, button="right"):
        self.page.mouse.move(*self._page_xy(x, y))
        self.page.mouse.up(button=button)

    # ----- window -----
    def set_window(self, state):  # "minimized" | "normal" | "maximized"
        if self.cdp and not self.hwnd:
            self.cdp.send("Browser.setWindowBounds", {"windowId": self.window_id, "bounds": {"windowState": state}})


class WindowIO:
    """Screen capture + real keyboard/mouse. Game window must be in front."""
    kind = "window"

    def __init__(self, cfg):
        self.cfg = cfg
        self.win = None

    def open(self):
        from .screen import GameWindow
        self.win = GameWindow(self.cfg["window"]["title_contains"])
        self.win.activate()

    def close(self):
        self.win = None

    def alive(self) -> bool:
        return self.win is not None

    def is_ready(self) -> bool:
        return self.alive() and not self.win.is_minimized() and self.win.is_foreground()

    def grab(self):
        return self.win.grab()

    def grab_preview(self):
        return self.win.grab()

    def press(self, key):
        import pydirectinput
        mods, main = parse_key(key)
        for m in mods:
            pydirectinput.keyDown(m)
        pydirectinput.press(main)
        for m in reversed(mods):
            pydirectinput.keyUp(m)

    def type_text(self, text):
        import pydirectinput
        pydirectinput.write(text, interval=0.03)

    def click(self, x, y):
        import pydirectinput
        pydirectinput.click(*self.win.to_screen(x, y))
        time.sleep(0.05)

    def mouse_down(self, x, y, button="right"):
        import pydirectinput
        pydirectinput.moveTo(*self.win.to_screen(x, y))
        pydirectinput.mouseDown(button=button)

    def mouse_move(self, x, y):
        import pydirectinput
        pydirectinput.moveTo(*self.win.to_screen(x, y))

    def mouse_up(self, x, y, button="right"):
        import pydirectinput
        pydirectinput.moveTo(*self.win.to_screen(x, y))
        pydirectinput.mouseUp(button=button)

    def set_window(self, state):
        pass
