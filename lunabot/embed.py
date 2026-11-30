"""Put the bot's Chrome window inside the app window (Windows only), so game + bot are one window.

The Chrome window becomes a child of a Tk frame (SetParent). Chrome still draws its own title bar and
thin borders inside the window, so the window is made a little bigger than the frame and shifted
up/left by those insets: only the web page stays visible.
"""
import ctypes
import ctypes.wintypes as W
import time

_u = ctypes.windll.user32
GWL_STYLE = -16
WS_CHILD, WS_VISIBLE = 0x40000000, 0x10000000
WS_POPUP, WS_CAPTION, WS_THICKFRAME = 0x80000000, 0x00C00000, 0x00040000
WS_SYSMENU, WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00080000, 0x00020000, 0x00010000
SWP_NOZORDER, SWP_FRAMECHANGED, SWP_SHOWWINDOW, SWP_NOACTIVATE = 0x0004, 0x0020, 0x0040, 0x0010

_u.GetWindowLongW.restype = ctypes.c_long
_u.SetWindowLongW.restype = ctypes.c_long


def find_window(title_prefix, timeout=8.0):
    """Top-level window whose title starts with `title_prefix` (waits up to `timeout` s)."""
    end = time.time() + timeout
    while True:
        found = []

        @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        def cb(h, _):
            buf = ctypes.create_unicode_buffer(512)
            _u.GetWindowTextW(h, buf, 512)
            if buf.value.startswith(title_prefix):
                found.append(h)
            return True

        _u.EnumWindows(cb, 0)
        if found or time.time() >= end:
            return found[0] if found else None
        time.sleep(0.2)


def attach(hwnd, host):
    """Make `hwnd` a borderless child of the `host` window."""
    style = _u.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
    style &= ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
    style |= WS_CHILD | WS_VISIBLE
    _u.SetParent(hwnd, host)
    _u.SetWindowLongW(hwnd, GWL_STYLE, ctypes.c_long(style))      # WS_POPUP removed -> fits a signed long


def place(hwnd, w, h, insets=(0, 0)):
    """Fill a w x h host; insets = (side, top) of Chrome's own frame, pushed outside the host."""
    side, top = insets
    flags = SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW | SWP_NOACTIVATE
    _u.SetWindowPos(hwnd, 0, -side, -top, w + 2 * side, h + top + side, flags)


def alive(hwnd) -> bool:
    return bool(hwnd) and bool(_u.IsWindow(hwnd))


class _GUIThreadInfo(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                ("hwndCaret", W.HWND), ("rcCaret", W.RECT)]


def has_focus(hwnd) -> bool:
    """True while Windows sends the keyboard to `hwnd` or one of its child windows (the game page).
    An embedded Chrome never sees its window lose focus, so the page cannot tell by itself."""
    g = _GUIThreadInfo()
    g.cbSize = ctypes.sizeof(g)
    if not hwnd or not _u.GetGUIThreadInfo(0, ctypes.byref(g)) or not g.hwndFocus:
        return False
    return g.hwndFocus == hwnd or bool(_u.IsChild(hwnd, g.hwndFocus))


def keys_held() -> bool:
    """True while the user physically holds any keyboard key (mouse buttons not counted)."""
    return any(_u.GetAsyncKeyState(vk) & 0x8000 for vk in range(0x08, 0xFF))
