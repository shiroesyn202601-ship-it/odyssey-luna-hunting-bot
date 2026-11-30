"""Image analysis: bar fill ratio, color calibration, monster template matching."""
from pathlib import Path

import cv2
import numpy as np


def crop(img, region):
    x, y, w, h = region
    return img[y:y + h, x:x + w]


def color_mask(bgr, hsv_ranges):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for lo, hi in hsv_ranges:
        mask |= cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
    return mask


def bar_ratio(img, region, hsv_ranges, col_fill=0.35) -> float:
    """Fill ratio (0..1) of a left-to-right bar.

    A column counts as filled when >= col_fill of its pixels match the bar color.
    The rightmost filled column is used, so the number text drawn over the bar
    does not lower the result.
    """
    roi = crop(img, region)
    if roi.size == 0:
        return 0.0
    mask = color_mask(roi, hsv_ranges) > 0
    filled = mask.mean(axis=0) >= col_fill
    # need 2 adjacent filled columns, to ignore isolated noise pixels
    pairs = np.flatnonzero(filled[:-1] & filled[1:])
    if pairs.size == 0:
        return 0.0
    return float(min(1.0, (pairs[-1] + 2) / roi.shape[1]))


def derive_hsv_ranges(img, region, hue_tol=10):
    """Build an HSV range from a full bar (its saturated, bright pixels)."""
    hsv = cv2.cvtColor(crop(img, region), cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(int)
    px = hsv[(hsv[:, 1] > 80) & (hsv[:, 2] > 80)]
    if len(px) < 10:
        raise ValueError("Warna bar tidak terdeteksi (terlalu sedikit piksel berwarna).")
    # circular median for hue (red wraps around 0/180)
    ang = px[:, 0] * (2 * np.pi / 180)
    h = int(round((np.arctan2(np.sin(ang).mean(), np.cos(ang).mean()) % (2 * np.pi)) * 180 / (2 * np.pi))) % 180
    s_min = int(max(60, np.percentile(px[:, 1], 10) - 40))
    v_min = int(max(60, np.percentile(px[:, 2], 10) - 50))
    lo, hi = h - hue_tol, h + hue_tol
    if lo < 0:
        return [[[0, s_min, v_min], [hi, 255, 255]], [[180 + lo, s_min, v_min], [180, 255, 255]]]
    if hi > 180:
        return [[[lo, s_min, v_min], [180, 255, 255]], [[0, s_min, v_min], [hi - 180, 255, 255]]]
    return [[[lo, s_min, v_min], [hi, 255, 255]]]


def find_bars(img, hsv_ranges, area, min_w=100, min_aspect=6):
    """Wide horizontal bars of a color inside area=(x,y,w,h); returns [x,y,w,h] largest first."""
    ax, ay, aw, ah = area
    mask = color_mask(crop(img, area), hsv_ranges)
    out = []
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if w >= min_w and h >= 4 and w >= min_aspect * h:
            out.append([ax + x, ay + y, w, h])
    out.sort(key=lambda b: -b[2] * b[3])
    return out


def find_color_blobs(img, hsv_ranges, min_area=250, max_area=6000, min_size=15, max_size=120,
                     exclude_regions=()):
    """Return [(cx, cy, area)] of blobs matching a monster color, largest first."""
    mask = color_mask(img, hsv_ranges)
    for x, y, w, h in exclude_regions:
        mask[y:y + h, x:x + w] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    out = []
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        area = cv2.contourArea(c)
        x, y, w, h = cv2.boundingRect(c)
        if min_area <= area <= max_area and min_size <= w <= max_size and min_size <= h <= max_size \
                and 0.5 <= w / h <= 2.5:
            out.append((x + w // 2, y + h // 2, int(area)))
    out.sort(key=lambda b: -b[2])
    return out


def load_templates(folder):
    out = []
    p = Path(folder)
    if p.is_dir():
        for f in sorted(p.glob("*.png")):
            t = cv2.imread(str(f), cv2.IMREAD_COLOR)
            if t is not None:
                out.append((f.name, t))
    return out


def find_monsters(img, templates, threshold=0.75, exclude_regions=()):
    """Return [(cx, cy, score, name)] for template matches, best first, overlaps removed."""
    work = img.copy()
    for x, y, w, h in exclude_regions:
        work[y:y + h, x:x + w] = 0
    hits = []
    for name, t in templates:
        th, tw = t.shape[:2]
        if th > work.shape[0] or tw > work.shape[1]:
            continue
        res = cv2.matchTemplate(work, t, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= threshold)
        for x, y in zip(xs, ys):
            hits.append((x + tw // 2, y + th // 2, float(res[y, x]), name, max(tw, th)))
    hits.sort(key=lambda h: -h[2])
    kept = []
    for h in hits:
        if all((h[0] - k[0]) ** 2 + (h[1] - k[1]) ** 2 > (0.6 * k[4]) ** 2 for k in kept):
            kept.append(h)
    return [(cx, cy, s, n) for cx, cy, s, n, _ in kept]


# ---------- EXP bar ----------
EXP_COLORS = [[[8, 120, 120], [30, 255, 255]]]   # orange fill of the EXP bar under MP


def find_exp_bar(img, hp_region, mp_region, hsv_ranges=EXP_COLORS):
    """Locate the EXP bar: an orange band just below the MP bar, same x/width as the HP bar.

    Returns [x, y, w, h] or None when no orange pixels are visible (e.g. EXP is ~0%).
    """
    hx, hy, hw, hh = hp_region
    mx, my, mw, mh = mp_region
    gap = max(8, my - hy)                       # vertical spacing between HP and MP bars
    y0 = my + mh
    roi = img[y0:y0 + int(gap * 3), max(0, hx - 6):hx + hw + 6]
    if roi.size == 0:
        return None
    rows = (color_mask(roi, hsv_ranges) > 0).sum(axis=1)
    if rows.max() < 3:
        return None
    band = np.flatnonzero(rows >= 0.5 * rows.max())
    top, bottom = int(band[0]), int(band[-1])
    if bottom - top + 1 < 3:
        return None
    return [hx, y0 + top + 1, hw, max(2, bottom - top - 1)]


# ---------- scene change (stuck detection) ----------
def scene_signature(img):
    """Small grayscale thumbnail of the middle of the screen (UI around the edges ignored)."""
    h, w = img.shape[:2]
    c = img[int(h * 0.2):int(h * 0.8), int(w * 0.2):int(w * 0.8)]
    return cv2.resize(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY), (96, 54), interpolation=cv2.INTER_AREA).astype(np.float32)


def scene_diff(sig_a, sig_b) -> float:
    """Mean absolute difference (0..255). Standing still ~<2, walking (camera follows) ~>20."""
    return float(np.abs(sig_a - sig_b).mean())


# ---------- death dialog ("Here!" / "Safe zone") ----------
def find_dialog_buttons(img):
    """Two equal blue buttons side by side near the middle of the screen (the resurrect dialog).

    Returns ((x, y) of the left button, (x, y) of the right button) or None.
    """
    h, w = img.shape[:2]
    y0, y1 = int(h * 0.3), int(h * 0.92)
    x0, x1 = int(w * 0.2), int(w * 0.8)
    hsv = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (98, 185, 50), (115, 255, 230))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    btns = []
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        if h * 0.012 <= bh <= h * 0.045 and 2.3 <= bw / bh <= 5.0 and a >= 0.6 * bw * bh:
            btns.append((x + x0, y + y0, bw, bh))
    best = None
    for i, a in enumerate(btns):
        for b in btns[i + 1:]:
            l, r = (a, b) if a[0] < b[0] else (b, a)
            gap = r[0] - (l[0] + l[2])
            if abs(l[1] - r[1]) <= 3 and abs(l[2] - r[2]) <= 0.15 * l[2] and abs(l[3] - r[3]) <= 3 \
                    and 0.1 * l[2] <= gap <= 0.6 * l[2]:
                cx, cy = (l[0] + r[0] + r[2]) / 2, l[1] + l[3] / 2
                d = abs(cx - w / 2) + abs(cy - h * 0.55)
                if best is None or d < best[0]:
                    best = (d, (l[0] + l[2] // 2, l[1] + l[3] // 2), (r[0] + r[2] // 2, r[1] + r[3] // 2))
    return (best[1], best[2]) if best else None


# ---------- map coordinates (top-right, next to the channel drop-down) ----------
_DIGITS = {
    "0": ".####.|##..##|##..##|##..##|##..##|##..##|##..##|.####.",
    "1": ".###..|..##..|..##..|..##..|..##..|..##..|..##..|.#####",
    "2": ".####.|.#..##|....##|....#.|...##.|..##..|.##...|######",
    "3": ".####.|....##|....#.|.####.|....#.|....#.|....#.|#####.",
    "4": "...##.|..###.|.####.|##.##.|######|...##.|...##.|...##.",
    "5": ".#####|.#....|.#....|.####.|....##|....##|.#..#.|.####.",
    "6": "..###.|.##...|##....|#####.|###.##|##..##|.#..##|.####.",
    "7": "######|....#.|...##.|...##.|...#..|..##..|..#...|.##...",
    "8": ".####.|##..##|.#..##|.####.|.##.#.|##..##|##..##|.####.",
    "9": ".####.|##..##|##..##|.#####|.....#|....##|.#.##.|.####.",
}
_DIGIT_TPL = {k: np.array([[c == "#" for c in row] for row in v.split("|")], np.float32)
              for k, v in _DIGITS.items()}
_PITCH, _DH = 6, 8            # digit cell at UI scale 1 (channel chevron = 16 px)


def find_coord_anchor(img):
    """The blue chevron button of the channel drop-down; the coordinates are right of it."""
    h, w = img.shape[:2]
    x0 = int(w * 0.6)
    roi = img[:int(h * 0.35), x0:]
    m = cv2.inRange(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV), (98, 140, 190), (118, 255, 255))
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    best = None
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        if 10 <= bw <= 32 and 10 <= bh <= 32 and 0.75 < bw / bh < 1.33 and a > 0.55 * bw * bh:
            anchor = (int(x + x0), int(y), int(bw), int(bh))
            if read_coords(img, anchor) is not None:
                d = (anchor, int(y))
                if best is None or d[1] < best[1]:
                    best = d
    return best[0] if best else None


def _coord_mask(img, anchor):
    x, y, bw, bh = anchor
    k = bw / 16.0
    cell = img[y:y + bh, x + bw + 2:x + bw + 2 + int(bw * 3.6)]
    if cell.size == 0:
        return None
    g = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
    s = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)[:, :, 1]
    m = ((g >= 100) & (s < 110)).astype(np.uint8)
    m[:, :int(4 * k)] = 0                                   # left border of the cell
    if abs(k - 1) > 0.05:
        m = cv2.resize(m, (int(round(m.shape[1] / k)), 16), interpolation=cv2.INTER_NEAREST)
    m[:2, :] = 0
    m[-2:, :] = 0
    m[:, m.sum(axis=0) >= 0.6 * m.shape[0]] = 0             # vertical border lines
    return m


def read_coords(img, anchor):
    """Read "x, y" map coordinates. Returns (x, y) ints or None when unreadable."""
    m = _coord_mask(img, anchor)
    if m is None:
        return None
    rows = np.flatnonzero(m.sum(axis=1) >= 3)
    if len(rows) == 0:
        return None
    base = int(rows[-1])
    top = base - _DH + 1
    if top < 0:
        return None
    tail = np.flatnonzero(m[base + 1:base + 3].any(axis=0))   # comma tail below the baseline
    if len(tail) == 0 or len(tail) > 3:
        return None
    cx = int(tail[0])

    def digit(x0):
        """(digit, mismatch) of the cell starting at x0, None when the cell is empty."""
        if x0 < 0 or x0 + _PITCH > m.shape[1]:
            return None
        c = m[top:base + 1, x0:x0 + _PITCH].astype(np.float32)
        if c.sum() < 4:
            return None
        return min((float(np.abs(c - t).sum()), k) for k, t in _DIGIT_TPL.items())[::-1]

    def number(start, step):
        s, cost, x = "", 0.0, start
        while (d := digit(x)) is not None and len(s) < 5:
            if d[1] > 10:
                return None                                  # not a digit here (misaligned)
            s = d[0] + s if step < 0 else s + d[0]
            cost += d[1]
            x += step
        return (len(s), -cost / len(s), s) if s else None

    # the gap around the comma differs (a space after it, wider or narrower): try a few cell positions and
    # keep the one that reads the most digits with the best match
    left = [r for r in (number(cx - _PITCH + d, -_PITCH) for d in (0, -1, 1, -2, 2)) if r]
    right = [r for r in (number(cx + d, _PITCH) for d in range(2, 14)) if r]
    if not left or not right:
        return None
    return int(max(left)[2]), int(max(right)[2])


def map_signature(img, anchor):
    """Grayscale crop of the map-name bar above the anchor; differs when the map changes."""
    x, y, bw, bh = anchor
    c = img[max(0, y - bh - 4):max(1, y - 2), max(0, x - 6 * bw):x + 4 * bw]
    if c.size == 0:
        return None
    return cv2.resize(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY), (160, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
