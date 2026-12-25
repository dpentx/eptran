#!/usr/bin/env python3
"""
eptran — eval/run_polish.py

Kalıp cilasını (scripts/lib/calque_polish.py) özgün cümlelerle dener: eval/gold/kalip-cumleleri.txt modele
gider, her öneri ve kodun kararı yazılır. Cümleler bu iş için yazıldığı için çıktı herkese açık loga girebilir.
Kota: ~4 bin token.

    python eval/run_polish.py             # GROQ_API_KEY_* gerekir
    python eval/run_polish.py --dry-run   # API'siz: cümleler gerçekten kalıp taşıyor mu
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from lib import calque_polish as cp, groq_client as gc  # noqa: E402

DATA = os.path.join(ROOT, "eval", "gold", "kalip-cumleleri.txt")


def load(path: str = DATA) -> list:
    with open(path, encoding="utf-8") as f:
        return [x.strip() for x in f if x.strip() and not x.startswith("#")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-wait", type=int, default=35, help="anahtarlar kilitliyken en çok kaç dakika beklensin")
    args = ap.parse_args(argv)
    rows = load()
    missing = [r for r in rows if not cp.find(r)]
    if missing:
        print("Kalıp taşımayan cümle:", *missing, sep="\n  ")
        return 1
    print(f"{len(rows)} cümle.")
    if args.dry_run:
        return 0
    lines, waited = [], 0

    def log(old, new, why):
        lines.append(f"{'✗ ' + why if why else '✓'}\n   {old}\n   {new}")

    while True:
        lines.clear()
        try:
            _, done = cp.polish("\n\n".join(rows), gc.get_clients(), [0], log)
            break
        except gc.AllKeysLockedError as e:
            wait = int(e.wait_seconds or 60) + 5
            if waited + wait > args.max_wait * 60:
                raise
            waited += wait
            print(f"Tüm keyler kilitli, {wait}s bekleniyor.", flush=True)
            time.sleep(wait)
    print("\n".join(lines))
    total = sum(done.values())
    report = f"Kalıp cilası: {done['cila']}/{total} cümle düzeltildi, {done['kaldı']} olduğu gibi kaldı."
    print("\n" + report)
    print(gc.usage_summary() or "")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report + "\n\n```\n" + "\n".join(lines) + "\n```\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
