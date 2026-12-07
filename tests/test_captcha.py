"""Captcha reading test on real captchas whose answer is known: tests/captcha/<answer>.png.

    python tests/test_captcha.py          test (leave-one-out: each captcha is read with the digit examples
                                          of the OTHER captchas only, like a captcha never seen before)
    python tests/test_captcha.py --seed   (re)make the bundled digit examples lunabot/templates/angka from all

Add every captcha the bot got wrong (picture from captcha-log/gambar, renamed to its right answer) and run
both: the examples learn it and the test shows whether the reading still holds for all the others.

Picture captchas ("Pick the one that matches." / "... that is different." / "Pick the lit button."):
tests/captcha/model-<anything>-jawab-<N>.png, N = the button to click (1 = leftmost). Not used for --seed.
"Type the digit in another colour.": tests/captcha/warna-<answer>-dari-<all digits>.png.
"""
import re
import shutil
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lunabot import captcha  # noqa: E402

SAMPLES = sorted((ROOT / "tests" / "captcha").glob("*.png"))
SEED = ROOT / "lunabot" / "templates" / "angka"


def load():
    out = []
    for f in SAMPLES:
        im = cv2.imread(str(f))
        box = captcha.find_box(im)
        if box is None:
            print(f"{f.name}: jendela captcha tidak ketemu")
            continue
        out.append((f.stem.split("-")[0], im, box))
    return out


def is_picture(answer):
    return answer in ("model", "warna")


def test_colour():
    """"Type the digit in another colour.": tests/captcha/warna-<answer>-dari-<all digits>.png."""
    ok = n = 0
    for f in SAMPLES:
        if not f.stem.startswith("warna-"):
            continue
        want = f.stem.split("-")[1]
        im = cv2.imread(str(f))
        box = captcha.find_box(im)
        r = captcha.read_colour_digit(im, box) if box is not None else None
        got = r["code"] if r else None
        n += 1
        ok += got == want
        print(f"{'OK   ' if got == want else 'SALAH'} {f.stem}: ketik {got} | {r['detail'] if r else '-'}")
    return ok, n


def test_pictures():
    """Picture captchas: the button read_pick / read_odd chooses must be the one in the file name."""
    ok = n = 0
    for f in SAMPLES:
        m = re.search(r"jawab-(\d+)", f.stem)
        if not f.stem.startswith("model-") or not m:
            continue
        im = cv2.imread(str(f))
        box = captcha.find_box(im)
        r = (captcha.read_pick(im, box) or captcha.read_odd(im, box)) if box is not None else None
        got = r["best"] + 1 if r else None
        good = got == int(m.group(1))
        n += 1
        ok += good
        print(f"{'OK   ' if good else 'SALAH'} {f.stem}: klik {got} | {r['detail'] if r else '-'}")
    return ok, n


def seed(samples):
    shutil.rmtree(SEED, ignore_errors=True)
    n = 0
    for answer, im, box in samples:
        if is_picture(answer):
            continue
        digits = captcha.segment(captcha._masks(captcha.code_area(im, box)))
        if len(digits) != len(answer):
            print(f"{answer}: dipotong jadi {len(digits)} angka, dilewati")
            continue
        n += captcha.learn(digits, answer, base=SEED)
    print(f"{n} contoh angka disimpan di {SEED}")


def test(samples):
    real = captcha._examples
    samples = [s for s in samples if not is_picture(s[0])]
    ok = 0
    for answer, im, box in samples:
        others = []
        for a2, im2, box2 in samples:
            if im2 is im:
                continue
            d2 = captcha.segment(captcha._masks(captcha.code_area(im2, box2)))
            if len(d2) == len(a2):
                others += list(zip(a2, d2))
        captcha._examples = lambda o=others: o
        r = captcha.read_code(im, box)
        good = r["code"] == answer
        ok += good
        print(f"{'OK   ' if good else 'SALAH'} {answer}: diketik {r['code']:<6} contoh {r['guess_tpl']:<10} "
              f"OCR {r['guess_ocr']:<6} ({r['how']})")
    captcha._examples = real
    print(f"\n{ok}/{len(samples)} benar (angka)\n")
    pok, pn = test_pictures()
    print(f"\n{pok}/{pn} benar (gambar)\n")
    cok, cn = test_colour()
    print(f"\n{cok}/{cn} benar (angka warna lain)")
    return ok == len(samples) and pok == pn and cok == cn


if __name__ == "__main__":
    s = load()
    if "--seed" in sys.argv:
        seed(s)
    else:
        sys.exit(0 if test(s) else 1)
