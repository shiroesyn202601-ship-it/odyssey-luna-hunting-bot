"""Find the game window and capture its client area (Windows only)."""
import ctypes
import time
from ctypes import wintypes

import mss
import numpy as np

user32 = ctypes.windll.user32


def set_dpi_aware() -> None:
    """Make screen coordinates match real pixels when Windows scaling is not 100%."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        user32.SetProcessDPIAware()


def _window_title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def find_window(title_contains: str):
    found = []
    needle = title_contains.lower()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and needle in _window_title(hwnd).lower():
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return found[0] if found else None


class GameWindow:
    def __init__(self, title_contains: str):
        self.title_contains = title_contains
        self.hwnd = find_window(title_contains)
        if not self.hwnd:
            raise RuntimeError(
                f"Jendela dengan judul mengandung '{title_contains}' tidak ditemukan. "
                "Buka game dulu, atau ubah window.title_contains di config.yaml."
            )
        self.title = _window_title(self.hwnd)
        self._sct = mss.mss()

    def rect(self):
        """Client area in screen coordinates: (left, top, width, height)."""
        r = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(r))
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return pt.x, pt.y, r.right - r.left, r.bottom - r.top

    def is_foreground(self) -> bool:
        return user32.GetForegroundWindow() == self.hwnd

    def is_minimized(self) -> bool:
        return bool(user32.IsIconic(self.hwnd))

    def activate(self) -> bool:
        """Bring the window to front. Windows blocks this unless the caller
        just sent input, so tap ALT first (standard workaround)."""
        if self.is_minimized():
            user32.ShowWindow(self.hwnd, 9)  # SW_RESTORE
        for _ in range(3):
            user32.keybd_event(0x12, 0, 0, 0)       # ALT down
            user32.keybd_event(0x12, 0, 2, 0)       # ALT up
            user32.BringWindowToTop(self.hwnd)
            user32.SetForegroundWindow(self.hwnd)
            time.sleep(0.2)
            if self.is_foreground():
                return True
        return False

    def grab(self) -> np.ndarray:
        """Return the client area as a BGR image."""
        left, top, w, h = self.rect()
        shot = self._sct.grab({"left": left, "top": top, "width": w, "height": h})
        return np.ascontiguousarray(np.array(shot)[:, :, :3])

    def to_screen(self, x: int, y: int):
        left, top, _, _ = self.rect()
        return left + int(x), top + int(y)
