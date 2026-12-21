#!/usr/bin/env python3
"""
eptran — scripts/volume_summary.py

Bir cildin Türkçe ÖZETİNİ (ozet.json) üretir. Ciltler arası bağlamın kaynağıdır: sonraki cilt
çevrilmeye başlarken bu özetin kısa hâli çeviri bağlamına girer (bkz. lib/previous_volume.py).

TEK Gemini isteği (ücretsiz kota günde ~20). Metnin tamamı gönderilmez: hikâye bölümlerinden
baş/orta/son örnekleri, toplam ~180 bin karakter. Ön/arka sayfalar (karakter tanımları,
çevirmen notları, telif) atlanır. FAIL-SOFT: anahtar yok, kota bitti ya da yanıt bozuksa
dosya yazılmaz, sıfır kodla çıkılır (yayın akışını engellemez).

ozet.json:
  {"slug", "olusturma", "kisa": "<=90 kelime", "uzun": "250-350 kelime",
   "karakterler": {"Ad": "bu ciltteki rolü"}, "acik_uclar": ["..."]}

Kullanım:
  python scripts/volume_summary.py <slug> --from-output            # convert.yml (kitap dalı)
  python scripts/volume_summary.py <slug> --library-dir DIR        # yayımlı cilt (library main)
      [--out YOL]    (varsayılan: output/<slug>/ozet.json ya da DIR/<seri>/<slug>/ozet.json)
"""
import argparse
import glob
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib.chapter_format import parse_chapter  # noqa: E402
from lib.chapter_titles import _GENERIC, _GENERIC_ALIASES  # noqa: E402
from lib.ner import representative_sample  # noqa: E402

SUMMARY_FILE = "ozet.json"
TOTAL_BUDGET = 180_000
MIN_STORY_CHARS = 1500

_SKIP = {tr for _, tr in _GENERIC} | {a for v in _GENERIC_ALIASES.values() for a in v} \
    | set(_GENERIC_ALIASES)

_SYSTEM = """Sen bir roman editörüsün. Sana bir light novel cildinin Türkçe çevirisinden bölüm
örnekleri verilecek (bölümler sırayla; [...] atlanan kısımları gösterir). Görevin bu cildi
SONRAKİ CİLDİN ÇEVİRMENİ için özetlemek: kim kimdir, ne oldu, ilişkiler nasıl değişti.

Kurallar:
- Türkçe yaz. Adları metinde geçtiği gibi yaz (çevirme, değiştirme).
- Uydurma: yalnızca metinde gördüğünü yaz. Emin değilsen yazma.
- "kisa": en fazla 90 kelime, tek paragraf; bir sonraki cildin başında bilinmesi gerekenler.
- "uzun": 250-350 kelime, olay sırasıyla.
- "karakterler": bu ciltte öne çıkan en fazla 15 karakter, her biri için bu ciltteki rolü
  (tek kısa cümle).
- "acik_uclar": bir sonraki cilde kalan en fazla 5 açık konu.

SADECE şu JSON'u döndür:
{"kisa": "", "uzun": "", "karakterler": {}, "acik_uclar": []}"""


def story_chapters(files: list) -> list:
    """[(no, başlık, gövde)] — ön/arka sayfalar ve çok kısa sayfalar hariç."""
    out = []
    for path in files:
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as f:
            title, body = parse_chapter(name, f.read())
        if title.strip() in _SKIP or len(body) < MIN_STORY_CHARS:
            continue
        out.append((int(name[:3]), title, body))
    return out


def build_input(chapters: list, budget: int = TOTAL_BUDGET) -> str:
    total = sum(len(b) for _, _, b in chapters) or 1
    parts = []
    for no, title, body in chapters:
        share = max(1500, int(budget * len(body) / total))
        parts.append(f"=== {title} ===\n{representative_sample(body, max_chars=share)}")
    return "\n\n".join(parts)


def _clean(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    kisa = raw.get("kisa") if isinstance(raw.get("kisa"), str) else ""
    uzun = raw.get("uzun") if isinstance(raw.get("uzun"), str) else ""
    if not kisa.strip():
        return None
    chars = {k.strip(): v.strip()[:200] for k, v in (raw.get("karakterler") or {}).items()
             if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()} \
        if isinstance(raw.get("karakterler"), dict) else {}
    ends = [e.strip()[:200] for e in (raw.get("acik_uclar") or []) if isinstance(e, str) and e.strip()]
    return {"kisa": kisa.strip()[:900], "uzun": uzun.strip()[:4000],
            "karakterler": dict(list(chars.items())[:15]), "acik_uclar": ends[:5]}


def summarize(slug: str, files: list, llm) -> dict | None:
    chapters = story_chapters(files)
    if not chapters:
        print(f"{slug}: özetlenecek hikâye bölümü yok.")
        return None
    raw = llm(_SYSTEM, build_input(chapters))
    if not raw:
        print(f"{slug}: Gemini yanıt vermedi (kota?), özet yazılmadı.")
        return None
    try:
        from lib.gemini_client import extract_json
        data = _clean(extract_json(raw))
    except Exception:
        data = None
    if not data:
        print(f"{slug}: Gemini yanıtı beklenen biçimde değil, özet yazılmadı.")
        return None
    return {"slug": slug, "olusturma": datetime.now(timezone.utc).date().isoformat(), **data}


def _default_llm():
    from lib import gemini_client as gem
    clients = gem.get_clients()
    if not clients:
        return None
    key_index = [0]

    def llm(system, user):
        try:
            return gem.call(clients, key_index, system, user, temperature=0.2)
        except gem.AllKeysExhausted:
            return None
    return llm


def _find_library_book(library_dir: str, slug: str):
    for d in sorted(glob.glob(os.path.join(library_dir, "*", slug))):
        if os.path.isdir(d) and not os.path.basename(os.path.dirname(d)).startswith("."):
            return d
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--from-output", action="store_true")
    src.add_argument("--library-dir")
    ap.add_argument("--out")
    args = ap.parse_args(argv)

    if args.from_output:
        book_dir = os.path.join("output", args.slug)
        files = sorted(glob.glob(os.path.join(book_dir, f"[0-9][0-9][0-9]_{args.slug}.txt")))
    else:
        book_dir = _find_library_book(args.library_dir, args.slug)
        if not book_dir:
            print(f"{args.slug}: library'de yok.")
            return 0
        files = sorted(glob.glob(os.path.join(book_dir, "[0-9][0-9][0-9].txt")))
    llm = _default_llm()
    if llm is None:
        print("Gemini anahtarı yok, özet atlandı.")
        return 0
    result = summarize(args.slug, files, llm)
    if not result:
        return 0
    out = args.out or os.path.join(book_dir, SUMMARY_FILE)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"{args.slug}: özet yazıldı ({out}, kısa: {len(result['kisa'].split())} kelime).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # özet yan üründür; yayın akışını asla bozmamalı
        print(f"Uyarı: cilt özeti üretilemedi: {e}")
        sys.exit(0)
