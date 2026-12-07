"""Is someone using THIS app window? Mouse moved / clicked over it, or a key typed while it is in front.
The bot's own keys and clicks go to Chrome through the page (CDP), not through Windows, so they don't count."""
import ctypes
import ctypes.wintypes as WT

_u = ctypes.windll.user32
GA_ROOT, GA_ROOTOWNER = 2, 3


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", WT.UINT), ("dwTime", WT.DWORD)]


def seconds_since_input() -> float:
    """Seconds since the last real key / mouse input in Windows (the bot's own keys go through the page
    (CDP), not through Windows, so they don't count)."""
    li = _LastInput()
    li.cbSize = ctypes.sizeof(li)
    if not _u.GetLastInputInfo(ctypes.byref(li)):
        return 1e9
    return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0


class IdleWatch:
    def __init__(self):
        self._pos = None
        self._input = None

    @staticmethod
    def _mine(hwnd, root):
        """hwnd belongs to the app window: the app itself, Chrome embedded in it, or a popup it owns."""
        if not hwnd:
            return False
        return root in (_u.GetAncestor(hwnd, GA_ROOT), _u.GetAncestor(hwnd, GA_ROOTOWNER))

    def user_active(self, root) -> bool:
        """True when the user touched the window `root` since the last call."""
        active = False
        pt = WT.POINT()
        _u.GetCursorPos(ctypes.byref(pt))
        pos = (pt.x, pt.y)
        over = self._mine(_u.WindowFromPoint(pt), root)
        if over and self._pos is not None and pos != self._pos:
            active = True                                   # mouse moved over the window
        if over and (_u.GetAsyncKeyState(0x01) & 0x8000 or _u.GetAsyncKeyState(0x02) & 0x8000):
            active = True                                   # mouse button held over the window
        self._pos = pos
        li = _LastInput()
        li.cbSize = ctypes.sizeof(li)
        if _u.GetLastInputInfo(ctypes.byref(li)):
            if self._input is not None and li.dwTime != self._input and self._mine(_u.GetForegroundWindow(), root):
                active = True                               # key / click while this window is in front
            self._input = li.dwTime
        return active


class MouseWatch:
    """The player moved the mouse (or pressed a mouse button) over the game area of this app window.
    The bot's own mouse actions go to Chrome through the page (CDP) and don't move the real pointer."""

    def __init__(self):
        self._pos = None

    def touched(self, root, rect) -> bool:
        """rect = (x, y, w, h) of the game on the screen; root = the app window (the pointer must be over it,
        not over another program in front)."""
        pt = WT.POINT()
        _u.GetCursorPos(ctypes.byref(pt))
        pos, last, self._pos = (pt.x, pt.y), self._pos, (pt.x, pt.y)
        x, y, w, h = rect
        if not (x <= pt.x < x + w and y <= pt.y < y + h) or not IdleWatch._mine(_u.WindowFromPoint(pt), root):
            return False
        if last is not None and pos != last:
            return True
        return bool(_u.GetAsyncKeyState(0x01) & 0x8000 or _u.GetAsyncKeyState(0x02) & 0x8000
                    or _u.GetAsyncKeyState(0x04) & 0x8000)
