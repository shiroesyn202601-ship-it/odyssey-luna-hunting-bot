"""Game accounts for auto login (shared by every window: window #1 uses account 1, window #2 account 2, ...).

Kept in accounts.yaml next to the app. Passwords are encrypted with Windows DPAPI (CryptProtectData): only
the same Windows user on the same PC can read them back; the file alone does not give them away.
"""
import base64
import ctypes
import ctypes.wintypes as W
import logging

import yaml

from .config import ROOT

log = logging.getLogger("lunabot")
PATH = ROOT / "accounts.yaml"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", W.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt(data: bytes, protect: bool) -> bytes:
    src, _keep = _blob(data)
    out = _Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):   # 0x1 = no UI
        raise OSError("DPAPI gagal")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def encrypt(text: str) -> str:
    return base64.b64encode(_crypt(text.encode("utf-8"), True)).decode("ascii") if text else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _crypt(base64.b64decode(token), False).decode("utf-8")
    except Exception:
        log.warning("Password akun tidak bisa dibaca (dibuat di user Windows / PC lain?) -> isi ulang.")
        return ""


def _clamp(v, lo, hi, default):
    try:
        return min(hi, max(lo, int(v)))
    except (TypeError, ValueError):
        return default


def load() -> dict:
    """{"auto_login": bool, "accounts": [{username, password (plain), server, character, channel}, ...]}"""
    data = {}
    if PATH.exists():
        try:
            data = yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
        except Exception as e:
            log.warning("accounts.yaml tidak bisa dibaca: %s", e)
    accs = []
    for a in data.get("accounts") or []:
        accs.append({"username": str(a.get("username") or ""), "password": decrypt(a.get("password") or ""),
                     "server": _clamp(a.get("server"), 1, 3, 1), "character": _clamp(a.get("character"), 1, 5, 1),
                     "channel": _clamp(a.get("channel"), 1, 3, 1)})
    return {"auto_login": bool(data.get("auto_login", True)), "accounts": accs}


def save(data: dict) -> None:
    out = {"auto_login": bool(data.get("auto_login", True)), "accounts": []}
    for a in data.get("accounts") or []:
        if not a.get("username"):
            continue
        out["accounts"].append({"username": a["username"], "password": encrypt(a.get("password") or ""),
                                "server": _clamp(a.get("server"), 1, 3, 1),
                                "character": _clamp(a.get("character"), 1, 5, 1),
                                "channel": _clamp(a.get("channel"), 1, 3, 1)})
    PATH.write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True), encoding="utf-8")


def for_window(slot: int):
    """Account used by window #slot (1-based), or None."""
    accs = load()
    if not accs["auto_login"] or slot < 1 or slot > len(accs["accounts"]):
        return None
    a = accs["accounts"][slot - 1]
    return a if a["username"] and a["password"] else None


def by_number(n: int):
    """Account number n (1-based) of the list, or None."""
    accs = load()["accounts"]
    if 1 <= n <= len(accs):
        a = accs[n - 1]
        return a if a["username"] and a["password"] else None
    return None


def number_of(username: str) -> int:
    """1-based place of this account in the list (0 = not in it)."""
    for i, a in enumerate(load()["accounts"], start=1):
        if username and a["username"] == username:
            return i
    return 0


def find(username: str):
    """Current data (password, server, ...) of the account with this username, or None."""
    for a in load()["accounts"]:
        if username and a["username"] == username and a["password"]:
            return a
    return None
