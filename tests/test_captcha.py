"""Captcha reading test on real captchas whose answer is known: tests/captcha/<answer>.png.

    python tests/test_captcha.py          test (leave-one-out: each captcha is read with the digit examples
                                          of the OTHER captchas only, like a captcha never seen before)
    python tests/test_captcha.py --seed   (re)make the bundled digit examples lunabot/templates/angka from all

Add every captcha the bot got wrong (picture from captcha-log/gambar, renamed to its right answer) and run
both: the examples learn it and the test shows whether the reading still holds for all the others.
"""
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


def seed(samples):
    shutil.rmtree(SEED, ignore_errors=True)
    n = 0
    for answer, im, box in samples:
        digits = captcha.segment(captcha._masks(captcha.code_area(im, box)))
        if len(digits) != len(answer):
            print(f"{answer}: dipotong jadi {len(digits)} angka, dilewati")
            continue
        n += captcha.learn(digits, answer, base=SEED)
    print(f"{n} contoh angka disimpan di {SEED}")


def test(samples):
    real = captcha._examples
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
    print(f"\n{ok}/{len(samples)} benar")
    return ok == len(samples)


if __name__ == "__main__":
    s = load()
    if "--seed" in sys.argv:
        seed(s)
    else:
        sys.exit(0 if test(s) else 1)
