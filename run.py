"""Command-line runner (without UI).

  python run.py --calibrate                 open game, run auto calibration
  python run.py --duration 300              open game and hunt for 300 seconds
  python run.py --mode window --duration 60 use the normal Chrome window instead
"""
import argparse
import logging
import time

from lunabot import config
from lunabot.screen import set_dpi_aware
from lunabot.worker import BotWorker


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["browser", "window"])
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--duration", type=float, default=0)
    ap.add_argument("--minimize", action="store_true", help="minimize the bot browser while hunting")
    ap.add_argument("--wait", type=float, default=5, help="seconds to wait after opening the game")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(config.LOG_PATH, encoding="utf-8")])
    set_dpi_aware()
    cfg = config.load()
    if args.mode:
        cfg["mode"] = args.mode
    w = BotWorker(cfg)
    w.start()
    w.send("open")
    time.sleep(args.wait)
    if args.calibrate:
        w.send("calibrate")
        time.sleep(6)
    if args.duration:
        if args.minimize:
            w.send("window", "minimized")
        w.send("start", args.duration)
        time.sleep(1)
        try:
            while w.running:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        s = w.bot.stats if w.bot else {}
        print(f"Selesai. Kill: {s.get('kills')} | Potion HP: {s.get('potion_hp')} | Potion MP: {s.get('potion_mp')}")
    w.send("quit")
    w.join(timeout=10)


if __name__ == "__main__":
    main()
