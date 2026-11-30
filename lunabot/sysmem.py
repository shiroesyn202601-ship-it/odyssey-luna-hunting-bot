"""Windows memory check: one game in Chrome needs a few GB of commit (RAM + page file). When Windows is close to
its limit, Chrome shows "Aw, Snap! Out of Memory" instead of the game."""
import ctypes
import ctypes.wintypes as WT
import os
from collections import defaultdict


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", WT.DWORD), ("dwMemoryLoad", WT.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _Counters(ctypes.Structure):
    _fields_ = [("cb", WT.DWORD), ("PageFaultCount", WT.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def status():
    """(free commit GB, commit limit GB, free RAM GB)."""
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    g = 1024 ** 3
    return m.ullAvailPageFile / g, m.ullTotalPageFile / g, m.ullAvailPhys / g


def top_users(n=4):
    """[(program, GB)] using the most memory (private commit), grouped by program name."""
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    pids = (WT.DWORD * 4096)()
    got = WT.DWORD()
    psapi.EnumProcesses(ctypes.byref(pids), ctypes.sizeof(pids), ctypes.byref(got))
    use = defaultdict(int)
    for pid in pids[:got.value // 4]:
        h = k32.OpenProcess(0x1000 | 0x0010, False, pid)       # limited query + vm read
        if not h:
            continue
        try:
            c = _Counters()
            c.cb = ctypes.sizeof(c)
            if not psapi.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
                continue
            buf = ctypes.create_unicode_buffer(520)
            size = WT.DWORD(520)
            name = "?"
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.splitext(os.path.basename(buf.value))[0]
            use[name] += c.PrivateUsage
        finally:
            k32.CloseHandle(h)
    return sorted(((k, v / 1024 ** 3) for k, v in use.items()), key=lambda kv: -kv[1])[:n]


def low_memory_warning(need_gb=3.0):
    """A message when there is not enough memory left for one more game, else None."""
    try:
        free, limit, _ = status()
        if free >= need_gb:
            return None
        tops = ", ".join(f"{n} {g:.1f} GB" for n, g in top_users())
    except Exception:
        return None
    return (f"Memori Windows hampir penuh: sisa {free:.1f} dari {limit:.0f} GB (RAM + pagefile).\n"
            f"Satu game butuh sekitar {need_gb:.0f} GB, jadi Chrome bisa menampilkan \"Aw, Snap! Out of Memory\".\n\n"
            f"Pemakai terbesar: {tops}.\n\n"
            "Tutup program yang tidak dipakai, atau perbesar pagefile Windows, lalu buka game lagi.")
