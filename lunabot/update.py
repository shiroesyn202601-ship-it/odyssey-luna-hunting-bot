"""Cek rilis terbaru di GitHub Releases dan (kalau diminta user) unduh installer-nya.

Tidak memasang apa pun sendiri: UI yang menampilkan info versi + catatan rilis, lalu user menekan tombol
Update. Pemasangan = jalankan installer yang terunduh lalu tutup app (installer menimpa file program).
Semua panggilan jaringan dibungkus try/except di pemanggil; fungsi di sini boleh melempar error."""
import json
import ssl
import urllib.request

from .version import __version__

REPO = "shiroesyn202601-ship-it/odyssey-luna-hunting-bot"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
_UA = "LunaHuntingBot-Updater"          # generic client name (GitHub butuh User-Agent; tanpa data pribadi)


def _ver_tuple(s):
    """'v1.6.0' / '1.6' / '1.6.0-beta' -> (1, 6, 0). Bagian non-angka diabaikan."""
    out = []
    for part in str(s).strip().lstrip("vV").split(".")[:3]:
        digits = "".join(c for c in part if c.isdigit())
        out.append(int(digits) if digits else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out)


def is_newer(latest, current=__version__):
    try:
        return _ver_tuple(latest) > _ver_tuple(current)
    except Exception:
        return False


def _ctx():
    try:
        c = ssl.create_default_context()      # di Windows memuat CA dari cert store sistem
        return c
    except Exception:
        return None


def check_latest(timeout=8):
    """Info rilis terbaru di GitHub: {'version', 'url', 'notes', 'page'}. 'url' = link unduh installer .exe
    (None kalau tak ada). Melempar error kalau jaringan/parse gagal -> pemanggil menangani."""
    req = urllib.request.Request(API_LATEST, headers={
        "User-Agent": _UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
        data = json.load(r)
    tag = data.get("tag_name") or ""
    url = None
    for a in data.get("assets") or []:
        name = (a.get("name") or "").lower()
        if name.endswith(".exe"):
            url = a.get("browser_download_url")
            break
    return {"version": tag.lstrip("vV"), "url": url,
            "notes": data.get("body") or "", "page": data.get("html_url") or RELEASES_PAGE}


def download(url, dest, progress=None, timeout=60):
    """Unduh url ke path dest. progress(terunduh_bytes, total_bytes) dipanggil berkala (total 0 kalau tak tahu).
    Mengembalikan dest. Melempar error kalau gagal."""
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(262144)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                try:
                    progress(done, total)
                except Exception:
                    pass
    return dest
