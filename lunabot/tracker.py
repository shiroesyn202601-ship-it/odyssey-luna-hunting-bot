"""EXP tracking from the EXP bar (0..1 of the current level)."""
import time

NOISE = 0.004          # ~1 pixel of a 170 px bar
CONFIRM = 3            # readings needed before a change is trusted


class ExpTracker:
    """Turns noisy EXP-bar readings into "levels gained", EXP/hour and time to next level.

    A change only counts after CONFIRM similar readings in a row, so a popup covering the bar
    for a moment is ignored. A big drop (bar refilling from the left) counts as a level-up;
    a small drop (death penalty) just moves the baseline without adding EXP.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.value = None       # last confirmed bar value
        self.gained = 0.0       # EXP gained, in levels (1.0 = one full level)
        self.levelups = 0
        self.since = None       # when measuring started (first confirmed reading)
        self._pending = []

    def update(self, ratio, now=None):
        if ratio is None:
            return
        now = now or time.time()
        self._pending.append(ratio)
        if len(self._pending) < CONFIRM:
            return
        self._pending = self._pending[-CONFIRM:]
        if max(self._pending) - min(self._pending) > 0.02:
            return                              # still changing / covered; wait until stable
        r = sum(self._pending) / CONFIRM
        if self.value is None:
            self.value, self.since = r, now
            return
        if r > self.value + NOISE:
            self.gained += r - self.value
            self.value = r
        elif r < self.value - 0.5:              # bar wrapped around -> level up
            self.levelups += 1
            self.gained += (1.0 - self.value) + r
            self.value = r
        elif r < self.value - NOISE:            # small loss (e.g. death penalty)
            self.value = r

    def rate_per_hour(self, now=None):
        """Levels per hour (0.25 = 25% of a level per hour), or None while measuring."""
        if self.since is None:
            return None
        el = (now or time.time()) - self.since
        if el < 60 or self.gained <= 0:
            return None
        return self.gained * 3600 / el

    def eta_seconds(self, now=None):
        rate = self.rate_per_hour(now)
        if not rate or self.value is None:
            return None
        return (1.0 - self.value) / rate * 3600
