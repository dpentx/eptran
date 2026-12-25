#!/usr/bin/env python3
"""
eptran — eval/run_polish.py

Kalıp cilasını (scripts/lib/calque_polish.py) dener.

    python eval/run_polish.py                       # özgün cümleler: her öneri ve kodun kararı yazılır
    python eval/run_polish.py --dry-run             # API'siz: cümleler gerçekten kalıp taşıyor mu
    python eval/run_polish.py --library DIR --volume knh-12 --limit 120

Özgün cümleler (eval/gold/kalip-cumleleri.txt) bu iş için yazıldı, çıktı herkese açık loga girebilir (~5 bin
token). --library kipi gerçek ciltte ölçer: hattın ham bölümlerini library geçmişinden alır, cilalar ve
sonucu elle düzeltilmiş sürümle karşılaştırır. Metin loga YAZILMAZ, yalnızca sayılar (100 cümle ~10 bin token).
"""
import argparse
import os
import re
import subprocess
import sys
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from lib import calque_polish as cp, chapter_format, groq_client as gc  # noqa: E402

DATA = os.path.join(ROOT, "eval", "gold", "kalip-cumleleri.txt")
# Hattın ham çıktısının library'deki son hâli; elle düzeltilmişi bugünkü hâli.
RAW = {"knh-02": "bc277d6", "knh-11": "6aea7eb", "knh-12": "ac89193", "knh-15": "99b903d"}
WAIT = {"kalan": 35 * 60}


def load(path: str = DATA) -> list:
    with open(path, encoding="utf-8") as f:
        return [x.strip() for x in f if x.strip() and not x.startswith("#")]


def polish(text: str, clients: list, key_index: list, log=None) -> tuple:
    """cp.polish; anahtarlar kilitliyse toplam WAIT kadar bekler."""
    while True:
        lines = []
        try:
            out = cp.polish(text, clients, key_index, lambda *a: lines.append(a))
            for a in lines if log else ():
                log(*a)
            return out
        except gc.AllKeysLockedError as e:
            wait = int(e.wait_seconds or 60) + 5
            if wait > WAIT["kalan"]:
                raise
            WAIT["kalan"] -= wait
            print(f"Tüm keyler kilitli, {wait}s bekleniyor.", flush=True)
            time.sleep(wait)


def invented(args) -> str:
    rows = load()
    missing = [r for r in rows if not cp.find(r)]
    if missing:
        sys.exit("Kalıp taşımayan cümle:\n  " + "\n  ".join(missing))
    print(f"{len(rows)} cümle.")
    if args.dry_run:
        return ""
    lines = []
    _, done = polish("\n\n".join(rows), gc.get_clients(), [0],
                     lambda old, new, why: lines.append(f"{'✗ ' + why if why else '✓'}\n   {old}\n   {new}"))
    print("\n".join(lines))
    return f"Kalıp cilası: {done['cila']}/{sum(done.values())} cümle düzeltildi, {done['kaldı']} olduğu gibi kaldı."


def _git(repo: str, *args) -> str:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


def _paragraphs(text: str) -> list:
    return [p.strip() for p in chapter_format.parse_chapter("000.txt", text)[1].split("\n") if p.strip()]


def _bag(text: str) -> set:
    return set(cp._words(text))


def align(raw: list, ref: list) -> list:
    """[(ham paragraf, düzeltilmiş paragraf)]; sayılar farklıysa sözcük benzerliğiyle, sırayı bozmadan."""
    if len(raw) == len(ref):
        return list(zip(raw, ref))
    bags, out, j = [_bag(x) for x in ref], [], 0
    for p in raw:
        a = _bag(p)
        score, k = max(((len(a & bags[k]) / (len(a | bags[k]) or 1), -k) for k in range(max(0, j - 3), min(len(ref), j + 6))),
                       default=(0, 0))
        if score > 0.2:
            out.append((p, ref[-k]))
            j = -k + 1
    return out


def real_volume(args) -> str:
    try:
        from sacrebleu.metrics import CHRF
    except ImportError:
        sys.exit("sacrebleu yüklü değil: pip install -r eval/requirements.txt")
    chrf, folder, ref = CHRF(), f"kusuriya/{args.volume}", args.raw or RAW[args.volume]
    raw_files = {os.path.basename(p): p for p in _git(args.library, "ls-tree", "-r", "--name-only", ref, folder).split("\n")
                 if re.match(r"\d{3}.*\.txt$", os.path.basename(p))}
    now_files = {os.path.basename(p): p for p in _git(args.library, "ls-tree", "-r", "--name-only", "HEAD", folder).split("\n")}
    chapters = []
    for name in sorted(raw_files):
        if name in now_files:
            pairs = align(_paragraphs(_git(args.library, "show", f"{ref}:{raw_files[name]}")),
                          _paragraphs(_git(args.library, "show", f"HEAD:{now_files[name]}")))
            pairs = [(a, b) for a, b in pairs if cp.find(a)]
            if pairs:
                chapters.append(pairs)
    total = sum(len(cp.find(a)) for c in chapters for a, _ in c)
    print(f"{args.volume}: {len(chapters)} bölümde kalıplı {total} cümle.")
    if args.dry_run:
        return ""
    clients, key_index, reasons, kinds, before, after = gc.get_clients(), [0], Counter(), Counter(), [], []
    calques, asked = Counter(), 0

    def nearest(sentence, target):
        parts = [target[a:b] for a, b in cp.sentences(target)] or [target]
        return max(chrf.sentence_score(sentence, [x]).score for x in parts)

    step = max(1, round(total / max(1, args.limit))) if args.limit else 1
    for pairs in chapters[::step]:
        rows = []
        text = "\n\n".join(a for a, _ in pairs)
        new, _ = polish(text, clients, key_index, lambda *a: rows.append(a))
        asked += len(rows)
        where = {}
        for a, b in pairs:
            for x, y in cp.sentences(a):
                where.setdefault(a[x:y], b)
        for old, suggestion, why in rows:
            kind = next(iter(cp.calques(old)), "?")
            reasons[why or "uygulandı"] += 1
            kinds[kind, not why] += 1
            if not why and old in where:
                before.append(nearest(old, where[old]))
                after.append(nearest(suggestion, where[old]))
        for name, t in (("ham", text), ("cila", new), ("düzeltilmiş", "\n".join(b for _, b in pairs))):
            calques[name] += sum(cp.calques(t).values())
        if args.limit and asked >= args.limit:
            break
    n = len(before)
    better = sum(b > a + 0.5 for a, b in zip(before, after))
    worse = sum(b < a - 0.5 for a, b in zip(before, after))
    out = [f"Kalıp cilası, {args.volume}: {reasons['uygulandı']}/{asked} cümle düzeltildi.",
           "Kararlar: " + ", ".join(f"{k} {v}" for k, v in reasons.most_common()),
           "Kalıba göre (düzeltilen/sorulan): " + ", ".join(
               f"{k} {kinds[k, True]}/{kinds[k, True] + kinds[k, False]}" for k in cp.KINDS),
           "Bu paragraflarda kalıp sayısı: " + ", ".join(f"{k} {v}" for k, v in calques.items())]
    if n:
        out.append(f"Elle düzeltilmiş en yakın cümleye benzerlik (chrF, {n} cümle): {sum(before) / n:.1f} → "
                   f"{sum(after) / n:.1f}; yaklaşan {better}, uzaklaşan {worse}, aynı {n - better - worse}.")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--library", help="eptran-library klonu (geçmişiyle)")
    ap.add_argument("--volume", default="knh-12", choices=sorted(RAW))
    ap.add_argument("--raw", help="ham sürümün commit'i (varsayılan: RAW tablosu)")
    ap.add_argument("--limit", type=int, default=0, help="en fazla kaç cümle (0 = hepsi)")
    args = ap.parse_args(argv)
    report = real_volume(args) if args.library else invented(args)
    if not report:
        return 0
    print("\n" + report + "\n" + gc.usage_summary())
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report.replace("\n", "\n\n") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
