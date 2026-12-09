"""Windows notifications (toast, bottom right) without extra installs: shown through Windows PowerShell, which
every Windows 10/11 has. Runs in the background; never raises."""
import base64
import logging
import subprocess
from xml.sax.saxutils import escape

log = logging.getLogger("lunabot")

# PowerShell's own app id: toasts need a registered app; this one exists on every Windows
_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

_SCRIPT = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml(@'
<toast duration="{duration}"><visual><binding template="ToastGeneric"><text>{title}</text><text>{body}</text>{image}</binding></visual>{audio}</toast>
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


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
        enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                          "-EncodedCommand", enc], creationflags=0x08000000,     # CREATE_NO_WINDOW
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
