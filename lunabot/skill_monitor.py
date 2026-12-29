"""Pemantau skill TERPISAH dari mekanisme berburu.

Tugasnya CUMA mengamati ikon skill di hotbar dan MENCATAT (ke panel/overlay sendiri, bukan log biasa):
  - "Skill [n] release"              -> ikon meredup = skill benar-benar keluar (cooldown mulai)
  - "Skill [n] selesai cooldown"     -> ikon bersih lagi = cooldown habis
  - "Skill [n] cooldown n,n detik"   -> lama cooldown yang terukur (dari cast TERAKHIR sampai ikon bersih)

Murni INFO. Tidak mengubah apa pun di mekanisme nyerang.

Cooldown game ini punya ANIMASI: begitu skill dipakai, seluruh ikon ditutup overlay gelap, lalu overlay itu
HILANG dari ATAS ke BAWAH seiring cooldown berjalan (habis = ikon bersih seluruhnya). Jadi kita ukur "fraksi
bagian ikon yang masih gelap": 1.0 saat baru cast, turun ke 0 saat cooldown selesai.

Penting: rotasi skill bisa menekan tombol yang sama berulang sebelum cooldown asli habis (kalau cooldown yang
dikonfigurasi lebih pendek dari aslinya). Supaya pembacaan tetap benar, tiap kali overlay gelap MELONJAK lagi
(cast baru) timer di-reset ke saat itu -> yang dilaporkan = waktu dari cast TERAKHIR sampai ikon bersih = cooldown
asli, bukan akumulasi beberapa cast.
"""
import collections
import logging
import time

import cv2
import numpy as np

log = logging.getLogger("lunabot")


def _fmt(d):
    return ("%.1f" % d).replace(".", ",")        # 1.2 -> "1,2" (koma, gaya Indonesia)


class SkillMonitor:
    DROP = 0.14         # kecerahan rata-rata turun >= 14% dari level "siap" -> cast/cooldown mulai
    COVER = 0.22        # satu BARIS ikon dianggap "masih ketutup overlay" kalau >= 22% lebih gelap dari saat siap
    CLEAR = 0.12        # fraksi gelap <= 12% -> cooldown selesai (ikon praktis bersih)
    RECAST = 0.25       # fraksi gelap melonjak >= 25% -> dianggap cast baru -> reset timer
    CONFIRM = 2         # butuh N frame berturut-turut sebelum menyimpulkan (anti-kedip)
    CD_MAX = 60.0       # cooldown > 60 dtk dianggap tak wajar -> tak dilaporkan (ikon ketutup hal lain, dll)
    PLATEAU = 3.0       # f berhenti surut (tak makin kecil) >= ini detik padahal ikon masih ketutup -> BUKAN
                        #   cooldown asli (skill-bar diredupkan serentak: mati/dialog/pause) -> jangan lapor

    # ---- diagnostik akurasi cooldown (sementara): rekam potongan ikon + nilai f tiap frame sepanjang 1 siklus
    #      cooldown, plus jeda antar-sample. Dari sini kelihatan: lag sampling (gap_maks) vs f yang mentok di
    #      atas CLEAR (mis. angka hitung-mundur di tengah ikon). Simpan di diagnostik/skill-cd/. ----
    DIAG = True
    DIAG_MAX_CYCLES = 12        # berhenti merekam setelah sekian siklus total (biar tak memenuhi disk)
    DIAG_BANDS = (0.75, 0.5, 0.25, 0.1)   # simpan potongan ikon saat f pertama kali turun melewati ambang ini

    def __init__(self):
        self.actions = collections.deque(maxlen=10)   # (waktu, nomor_skill, teks, jumlah) utk overlay terpisah
        self.slots = {}         # nomor skill -> (x, y, w, h) kotak ikon di layar
        self.ready = False
        self._diag_n = 0
        self._hist = {}        # berapa siklus cooldown sudah direkam diagnostiknya (dibatasi DIAG_MAX_CYCLES)
        self._reset_state()

    def _reset_state(self):
        self.rl = {}            # nomor -> kecerahan rata-rata "siap" (dilacak hanya saat tidak cooldown -> anti-drift)
        self.ref = {}           # nomor -> profil kecerahan per-BARIS saat siap (acuan hitung fraksi gelap)
        self.on_cd = {}         # nomor -> sedang cooldown?
        self.rel_at = {}        # nomor -> waktu cast TERAKHIR (reset tiap overlay melonjak lagi)
        self.last_f = {}        # nomor -> fraksi gelap frame sebelumnya (deteksi cast baru)
        self._drop_cnt = {}     # nomor -> frame berturut kecerahan anjlok (konfirmasi cast)
        self._drop_t0 = {}      # nomor -> waktu frame anjlok pertama
        self._clear_cnt = {}    # nomor -> frame berturut ikon bersih (konfirmasi cooldown selesai)
        self._fsamp = {}        # nomor -> [(t, f), ...] sample selama cooldown (buat ekstrapolasi waktu bersih)
        self._fbest = {}        # nomor -> f terendah yang pernah terlihat siklus ini (deteksi plateau)
        self._fbest_at = {}     # nomor -> waktu f terendah itu tercapai
        self._taint = {}        # nomor -> siklus ini "tercemar" (redup/mati/pause) -> jangan lapor durasinya
        self._diag = {}         # nomor -> rekaman siklus cooldown yang sedang berjalan (diagnostik)
        self._press = {}        # nomor -> waktu-waktu tombolnya ditekan bot (beberapa terakhir)
        self._ready_at = {}     # nomor -> waktu frame terakhir yang menunjukkan ikon SIAP (bersih)
        self._prev_t = {}       # nomor -> waktu sample sebelumnya (cari tekan tombol penyebab cast baru)
        self._free_at = {}      # nomor -> perkiraan saat cooldown terakhir habis (ikon bebas lagi)
        self._clear_t0 = {}     # nomor -> waktu sample PERTAMA yang sudah bersih (batas atas waktu selesai)

    def note_press(self, num, t):
        """Bot menekan tombol skill ini pada waktu t. Cast-nya = tekan PERTAMA setelah ikon terlihat siap:
        itulah awal cooldown yang tepat (deteksi lewat frame bisa telat 1-2 dtk karena tick lambat)."""
        q = self._press.setdefault(int(num), collections.deque(maxlen=8))
        q.append(t)

    def _cast_time(self, num, after, fallback):
        """Waktu tekan tombol pertama sesudah `after` (dan tak lebih dari 3 dtk sebelum fallback), else fallback."""
        ps = [p for p in self._press.get(num, ()) if after - 0.05 <= p <= fallback + 0.05 and fallback - p <= 3.0]
        return min(ps) if ps else fallback

    def configure(self, skills, skill_nums, hotbar):
        """Petakan tiap skill AKTIF ke kotak ikonnya (berdasarkan tombolnya). hotbar = {'skills':[{key,slot}]}."""
        self.slots = {}
        self._reset_state()
        self._hist = {}         # nomor -> cooldown terukur beberapa siklus terakhir
        by_key = {}
        for e in (hotbar or {}).get("skills") or []:
            if e.get("slot"):
                by_key[str(e.get("key"))] = e["slot"]
        for s, num in zip(skills or [], skill_nums or []):
            slot = by_key.get(str(s.get("key")))
            if slot:
                self.slots[int(num)] = tuple(int(v) for v in slot)
        self.ready = bool(self.slots)
        return self.ready

    def _push(self, num, text):
        """Tambah satu baris ke overlay monitor. Baris sama persis berturut-turut hanya menambah hitungan."""
        now = time.time()
        last = self.actions[-1] if self.actions else None
        if last and last[1] == num and last[2] == text:
            self.actions[-1] = (now, num, text, last[3] + 1)
        else:
            self.actions.append((now, num, text, 1))
        log.debug("[pantau] skill %d: %s", num, text)

    @staticmethod
    def _rows(frame, slot):
        """Kecerahan rata-rata per BARIS ikon (buang bingkai kiri/kanan & nomor sudut). Array shape (h,)."""
        x, y, w, h = slot
        px = max(3, int(w * 0.12))
        py = max(1, int(h * 0.04))
        c = frame[y + py:y + h - py, x + px:x + w - px]
        if c.size == 0:
            return None
        return cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).mean(axis=1)

    def observe(self, frame, now=None):
        """Dipanggil sekali per tick dengan frame yang sudah ada. Hanya membaca + mencatat."""
        if not self.ready or frame is None:
            return
        now = now or time.time()
        H, W = frame.shape[:2]
        for num, slot in self.slots.items():
            x, y, w, h = slot
            if x < 0 or y < 0 or x + w > W or y + h > H:
                continue                        # ikon di luar frame (layar diubah ukurannya sejak kalibrasi)
            rows = self._rows(frame, slot)
            if rows is None or rows.size == 0:
                continue
            b = float(rows.mean())
            ref = self.ref.get(num)
            if ref is None or ref.shape != rows.shape:
                self.ref[num] = rows
                self.rl[num] = b
                self.on_cd[num] = False
                self._drop_cnt[num] = 0
                continue

            if not self.on_cd.get(num, False):
                rl = self.rl[num]
                if b < rl * (1 - self.DROP):            # SIAP -> kecerahan anjlok = cast baru keluar
                    c = self._drop_cnt.get(num, 0) + 1
                    self._drop_cnt[num] = c
                    if c == 1:
                        self._drop_t0[num] = now
                    if c >= self.CONFIRM:
                        self.on_cd[num] = True
                        # the cast = first press after the icon became free again: the (estimated) end of the last
                        # cooldown, else the last frame that showed it ready
                        free = self._free_at.get(num, self._ready_at.get(num, 0.0))
                        self.rel_at[num] = self._cast_time(num, free, self._drop_t0.get(num, now))
                        self._clear_t0.pop(num, None)
                        self.last_f[num] = 1.0
                        self._clear_cnt[num] = 0
                        self._fsamp[num] = []
                        self._fbest[num], self._fbest_at[num] = 1.0, now
                        self._taint[num] = False
                        self._push(num, "release")
                        self._diag_start(num, frame, slot, now, rl)
                else:                                   # tetap siap: lacak acuan PELAN (hanya di sini -> anti-drift)
                    self._drop_cnt[num] = 0
                    self._ready_at[num] = now
                    self.rl[num] = rl * 0.9 + b * 0.1
                    self.ref[num] = ref * 0.9 + rows * 0.1
            else:
                # SEDANG COOLDOWN: hitung fraksi baris yang masih lebih gelap dari acuan siap (overlay gelap)
                covered = rows < ref * (1 - self.COVER)
                f = float(covered.mean())
                recast = f >= self.last_f.get(num, 1.0) + self.RECAST
                if recast:                              # overlay melonjak lagi = cast baru -> reset timer & riwayat
                    self.rel_at[num] = self._cast_time(num, self._prev_t.get(num, now), now)
                    self._clear_t0.pop(num, None)
                    self._fsamp[num] = []
                    self._fbest[num], self._fbest_at[num] = 1.0, now
                    self._taint[num] = False
                self.last_f[num] = f
                self._prev_t[num] = now
                self._fsamp.setdefault(num, []).append((now, f))
                self._diag_sample(num, frame, slot, now, b, f, covered, recast)
                # plateau: f tak lagi makin kecil padahal ikon masih ketutup -> bukan cooldown (redup/mati/pause)
                if f < self._fbest.get(num, 1.0) - 0.02:
                    self._fbest[num], self._fbest_at[num] = f, now
                elif f > self.CLEAR and now - self._fbest_at.get(num, now) > self.PLATEAU:
                    self._taint[num] = True
                if f <= self.CLEAR:                     # ikon praktis bersih -> cooldown selesai
                    c = self._clear_cnt.get(num, 0) + 1
                    self._clear_cnt[num] = c
                    if f <= 0.02 and num not in self._clear_t0:
                        self._clear_t0[num] = now      # first frame with the icon FULLY clean (upper bound)
                    if c >= self.CONFIRM:
                        self.on_cd[num] = False
                        self.rl[num] = b
                        self.ref[num] = rows
                        self._drop_cnt[num] = 0
                        rel = self.rel_at.get(num, now)
                        # durasi dari waktu bersih yang DIEKSTRAPOLASI (bukan waktu deteksi yang telat karena
                        # jeda sampling) -> angka stabil & tak membengkak
                        est = self._est_clear(self._fsamp.get(num, []), rel if self._anchored(num, rel) else None)
                        first_clear = self._clear_t0.get(num, now)
                        clear_t = first_clear if est is None else min(max(est, rel), first_clear)
                        self._free_at[num] = clear_t
                        dur = clear_t - rel
                        self._diag_end(num, frame, slot, now, now - rel, dur, self._taint.get(num, False))
                        if not self._taint.get(num, False):
                            self._push(num, "selesai cooldown")
                            if 0.1 <= dur <= self.CD_MAX:
                                # one cycle can be off (a press the game ignored, a late frame): show the
                                # middle value of the last 5 measurements -> steady, close to the real cooldown
                                hist = self._hist.setdefault(num, collections.deque(maxlen=5))
                                hist.append(dur)
                                self._push(num, "cooldown %s detik" % _fmt(float(np.median(hist))))
                                log.debug("[pantau] skill %d cooldown siklus ini %.2f, median %.2f", num, dur,
                                          float(np.median(hist)))
                        self._fsamp[num] = []
                else:
                    self._clear_cnt[num] = 0

    def _anchored(self, num, rel):
        """rel is the time of a real key press (not a guess from a late frame)."""
        return any(abs(p - rel) < 1e-6 for p in self._press.get(num, ()))

    def _est_clear(self, samples, rel=None):
        """Perkiraan waktu (absolut) ikon benar-benar bersih (f->0), diekstrapolasi dari kemiringan sample yang
        MASIH ketutup -> tak terpengaruh jeda sampling lebar yang bikin durasi membengkak. None jika data kurang.
        samples: [(t, f), ...] urut waktu selama cooldown."""
        cov = [(t, f) for (t, f) in samples if self.CLEAR < f < 0.97]
        if rel is not None and not cov:                 # sparse frames: only an almost-clean one -> still a point
            cov = [(t, f) for (t, f) in samples if 0.02 < f < 0.97][-1:]
        if rel is not None and cov:                     # cast time known exactly (key press): overlay = full (1.0)
            ts = np.array([rel] + [t for t, _ in cov])  #   then -> the line through it and the surutting samples
            fs = np.array([1.0] + [f for _, f in cov])
            if len(ts) >= 3:
                slope, icpt = np.polyfit(ts, fs, 1)
                est = -icpt / slope if slope < 0 else None
            else:
                slope = (fs[1] - 1.0) / max(1e-3, ts[1] - rel)
                est = rel - 1.0 / slope if slope < 0 else None
            if est is not None:
                return max(float(ts[-1]), float(est))
        if len(cov) >= 3:                               # garis lurus lewat SEMUA sample yang sedang surut (overlay
            ts = np.array([t for t, _ in cov])          #   surut rata dari atas ke bawah) -> tak goyah oleh satu
            fs = np.array([f for _, f in cov])          #   sample yang waktunya meleset
            if np.ptp(ts) > 0.3:
                slope, icpt = np.polyfit(ts, fs, 1)
                if slope < 0:
                    return max(float(ts[-1]), -icpt / slope)
        if len(cov) >= 2:
            (t1, f1), (t2, f2) = cov[-2], cov[-1]
            if t2 > t1 and f1 > f2:                     # menurun -> proyeksikan ke f=0
                slope = (f2 - f1) / (t2 - t1)           # < 0
                return t2 - f2 / slope
            return t2
        if len(cov) == 1:                               # satu sample ketutup + sample bersih sesudahnya
            t1, f1 = cov[0]
            after = [(t, f) for (t, f) in samples if t > t1 and f < f1]
            if after:
                t2, f2 = after[0]
                slope = (f2 - f1) / (t2 - t1)
                if slope < 0:
                    return t1 - f1 / slope
            return t1
        return None

    # ---------- diagnostik akurasi cooldown (lihat catatan di atas kelas) ----------
    @staticmethod
    def _crop(frame, slot):
        """Potongan penuh kotak ikon (tanpa dipangkas) -> supaya angka hitung-mundur / badge di sudut ikut terlihat."""
        x, y, w, h = slot
        return frame[max(0, y):y + h, max(0, x):x + w].copy()

    def _diag_start(self, num, frame, slot, now, rl):
        if not self.DIAG or self._diag_n >= self.DIAG_MAX_CYCLES:
            return
        try:
            from . import diag
            self._diag_n += 1
            c = self._diag_n
            self._diag[num] = {"c": c, "t0": now, "last": now, "n": 0, "gap": 0.0, "fmin": 1.0, "bands": set()}
            diag.save("skill%d-c%02d-00rel.png" % (num, c), self._crop(frame, slot), sub="skill-cd")
            diag.text("skill%d.csv" % num,
                      "# siklus %d mulai jam=%s b_siap=%.1f  (kolom: t_sejak_rilis,jeda,b,f,tertutup/total,catatan)"
                      % (c, time.strftime("%H:%M:%S"), rl), sub="skill-cd")
        except Exception as e:
            log.debug("diag cooldown start gagal: %s", e)

    def _diag_sample(self, num, frame, slot, now, b, f, covered, recast):
        d = self._diag.get(num)
        if d is None:
            return
        try:
            from . import diag
            dt = now - d["last"]
            d["last"], d["n"] = now, d["n"] + 1
            d["gap"], d["fmin"] = max(d["gap"], dt), min(d["fmin"], f)
            diag.text("skill%d.csv" % num, "%.2f,%.2f,%.1f,%.3f,%d/%d,%s"
                      % (now - d["t0"], dt, b, f, int(covered.sum()), int(covered.size),
                         "CAST-BARU" if recast else ""), sub="skill-cd")
            for band in self.DIAG_BANDS:
                if f <= band and band not in d["bands"]:
                    d["bands"].add(band)
                    diag.save("skill%d-c%02d-f%02d.png" % (num, d["c"], int(band * 100)),
                              self._crop(frame, slot), sub="skill-cd")
        except Exception as e:
            log.debug("diag cooldown sample gagal: %s", e)

    def _diag_end(self, num, frame, slot, now, dur_raw, dur_est, taint):
        d = self._diag.pop(num, None)
        if d is None:
            return
        try:
            from . import diag
            diag.save("skill%d-c%02d-99clear.png" % (num, d["c"]), self._crop(frame, slot), sub="skill-cd")
            diag.text("skill%d.csv" % num,
                      "# BERSIH dur_lama=%.2f dur_baru=%.2f%s sampel=%d jeda_maks=%.2f f_min=%.3f\n"
                      % (dur_raw, dur_est, " (TERCEMAR-tak_dilaporkan)" if taint else "",
                         d["n"], d["gap"], d["fmin"]), sub="skill-cd")
        except Exception as e:
            log.debug("diag cooldown end gagal: %s", e)
