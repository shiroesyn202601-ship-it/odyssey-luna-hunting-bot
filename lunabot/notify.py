"""Windows notifications (toast, bottom right) without extra installs: shown through Windows PowerShell, which
every Windows 10/11 has. Runs in the background; never raises."""
import base64
import logging
import subprocess
import threading
from xml.sax.saxutils import escape

log = logging.getLogger("lunabot")

# PowerShell's own app id: toasts need a registered app; this one exists on every Windows
_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

_LOAD = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
"""

# One PowerShell kept running with the WinRT types already loaded: a toast then shows at once instead of after
# the 1-3 s it takes to start PowerShell (the captcha was often answered before "Captcha muncul!" appeared).
# It reads one base64 (UTF-8) script per line from stdin.
_SERVER = _LOAD + r"""
while (($l = [Console]::In.ReadLine()) -ne $null) {
  try { Invoke-Expression ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($l))) } catch {}
}
"""

_SCRIPT = r"""
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml(@'
<toast duration="{duration}"><visual><binding template="ToastGeneric"><text>{title}</text><text>{body}</text>{image}</binding></visual>{audio}</toast>
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


_lock = threading.Lock()
_server = None


def _powershell(script, stdin=None):
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             "-EncodedCommand", enc], creationflags=0x08000000,     # CREATE_NO_WINDOW
                            stdin=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def warm():
    """Start the waiting PowerShell now (in the background), so the first toast is quick too."""
    global _server
    with _lock:
        if _server is None or _server.poll() is not None:
            try:
                _server = _powershell(_SERVER, stdin=subprocess.PIPE)
            except Exception as e:
                log.debug("PowerShell notifikasi tidak bisa disiapkan: %s", e)
                _server = None
        return _server


def _send(script):
    """Hand the toast to the waiting PowerShell; when that fails, a fresh PowerShell (slower) shows it."""
    line = base64.b64encode(script.encode("utf-8")) + b"\n"
    srv = warm()
    if srv is not None:
        try:
            with _lock:
                srv.stdin.write(line)
                srv.stdin.flush()
            return
        except Exception as e:
            log.debug("PowerShell notifikasi putus, pakai yang baru: %s", e)
    _powershell(_LOAD + script)


def toast(title, body, quiet=False, image=None):
    """quiet: no sound and a short toast (good news: nothing to do). image: picture file shown under the text
    (e.g. the captcha that was answered)."""
    try:
        from pathlib import Path
        img = ""
        if image and Path(image).exists():
            img = f'<image src="{escape(Path(image).resolve().as_uri(), {chr(34): "&quot;"})}"/>'
        audio = '<audio silent="true"/>' if quiet else '<audio src="ms-winsoundevent:Notification.Reminder"/>'
        script = (_SCRIPT.replace("{title}", escape(title)).replace("{body}", escape(body))
                  .replace("{app}", _APP_ID).replace("{audio}", audio).replace("{image}", img)
                  .replace("{duration}", "short" if quiet else "long"))
        _send(script)
    except Exception as e:
        log.debug("Notifikasi Windows gagal: %s", e)
    if quiet:
        return
    try:
        import winsound
        winsound.MessageBeep(0x30)                      # MB_ICONEXCLAMATION sound, also when toasts are off
    except Exception:
        pass


def bring_to_front(hwnd):
    """Restore (if minimized) and put a window on top of the others, and flash its taskbar button.
    Windows doesn't let a background app take the keyboard focus; on top + flashing is what it allows."""
    try:
        import ctypes
        import ctypes.wintypes as W
        u = ctypes.windll.user32
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)                       # SW_RESTORE
        flags = 0x0001 | 0x0002 | 0x0040                # NOSIZE | NOMOVE | SHOWWINDOW
        u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)     # HWND_TOPMOST ...
        u.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)     # ... then back to normal: stays in front, not pinned
        u.SetForegroundWindow(hwnd)

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", W.UINT), ("hwnd", W.HWND), ("dwFlags", W.DWORD), ("uCount", W.UINT),
                        ("dwTimeout", W.DWORD)]
        fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)   # caption+tray, until in front
        u.FlashWindowEx(ctypes.byref(fi))
    except Exception as e:
        log.debug("Jendela tidak bisa dibawa ke depan: %s", e)


def who(slot, account=None, character=""):
    """ "Jendela #2 · zaqmlp01 · Naotsugu": which game a notification is about (several windows may run)."""
    acc = (account or {}).get("username") if isinstance(account, dict) else account
    return " · ".join(p for p in (f"Jendela #{slot}", acc or "", character or "") if p)
