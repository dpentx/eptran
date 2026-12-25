"""
eptran — scripts/style_report.py

Ciltlerin "çeviri kalıbı" sayılarını karşılaştırır (lib/style_metrics.py; LLM yok, kota yok). Prompt ya
da model değiştirmeden önce ve sonra ölçmek için:

    python scripts/style_report.py output/knh-3 output/knh-04
    python scripts/style_report.py --chapters output/knh-04      # bölüm bölüm de yazar

Her argüman bir bölüm klasörüdür (NNN*.txt; çalışma ya da yayın biçimi, yani eptran'ın output/<slug>/
klasörü de library'nin <seri>/<slug>/ klasörü de olur). Metin yazdırılmaz, yalnızca sayılar.
"""
import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import style_metrics as sm  # noqa: E402


def read_dir(path: str) -> list:
    """[(no, kaynak_başlığı, metin)] — consistency_report._read_chapters ile aynı biçim."""
    out = []
    for p in sorted(glob.glob(os.path.join(path, "[0-9][0-9][0-9]*.txt"))):
        with open(p, encoding="utf-8") as f:
            text = f.read().strip()
        first = text.splitlines()[0] if text else ""
        out.append((int(os.path.basename(p)[:3]), first.lstrip("# ").strip(), text))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Ciltlerin çeviri kalıbı sayıları (1000 kelimede).")
    ap.add_argument("dirs", nargs="+", help="bölüm klasörleri (NNN*.txt)")
    ap.add_argument("--chapters", action="store_true", help="bölüm bölüm de yaz")
    args = ap.parse_args(argv)
    print(f"Referans (1000 kelimede): hattın önceki ham çıktısı ~{sm.REFERENCE['ham']}, "
          f"elle düzeltilmiş ciltler ~{sm.REFERENCE['duzeltilmis']}")
    for d in args.dirs:
        chapters = read_dir(d)
        if not chapters:
            print(f"{d}: bölüm bulunamadı")
            continue
        st = sm.book_stats(chapters)
        kinds = ", ".join(f"{k} {st['found'][k]}" for k in sm.KINDS)
        print(f"{d}: {st['density']:.2f} ({len(st['chapters'])} bölüm, {st['skipped']} atlandı, "
              f"{st['words']} kelime; {kinds})")
        if args.chapters:
            for no, words, dens, _found in st["chapters"]:
                print(f"  {no:3d}: {dens:5.2f}  ({words} kelime)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
