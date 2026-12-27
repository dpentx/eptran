#!/usr/bin/env python3
"""
eptran manga hattı (İSKELET) — bir cildin sayfalarını Türkçeye çevirip yeni bir CBZ üretir.

    python manga/pipeline.py <cilt.cbz | sayfa-klasörü> --slug ornek-1 [--series kusuriya]
                             [--pages 1-10] [--out manga-out/ornek-1] [--dry-run]

Her sayfa için: (1) görsel model yazıları bulur ve okur (mangalib/vision.py), (2) sayfanın
bütün yazıları birlikte çevrilir (mangalib/translate.py), (3) çeviri sayfaya dizilir
(mangalib/render.py). Çıktılar:
    <out>/json/NNN.json   sayfanın blokları (kutu, tür, özgün metin, çeviri) — kayıt noktası
    <out>/pages/NNN.png   çevrilmiş sayfa
    <out>/ceviri.json     bütün cildin blokları
    <out>/<slug>_tr.cbz   çevrilmiş cilt

KALDIĞI YERDEN DEVAM: json/NNN.json varsa o sayfa için görsel model ve çeviri yeniden
çağrılmaz (Gemini kotası günde anahtar başına ~20 istek). Kota biterse çalıştırma o ana kadarki
sayfaları kaydedip 0 koduyla durur; aynı komut ertesi gün kalanları işler.

--dry-run: ağa çıkmaz; yalnızca sayfaları sayar ve seçimi gösterir.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

from mangalib import pages as pg  # noqa: E402
from mangalib.blocks import TextBlock, page_record  # noqa: E402


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def run(src: str, out_dir: str, slug: str, *, detect, translate, render,
        page_spec: str | None = None, log=print) -> dict:
    """detect(page, size) -> [TextBlock] | None; translate(blocks, prev_lines) -> [str];
    render(image_bytes, blocks) -> png baytı. Kota bitince detect/translate QuotaStop fırlatır."""
    all_pages = pg.read_pages(src)
    chosen = pg.select(all_pages, page_spec)
    index = {id(p): i for i, p in enumerate(all_pages, 1)}
    done, skipped, stopped = 0, [], None
    prev_lines = []
    for page in chosen:
        no = index[id(page)]
        jpath = os.path.join(out_dir, "json", f"{no:03d}.json")
        ppath = os.path.join(out_dir, "pages", f"{no:03d}.png")
        record = _load_json(jpath)
        if record is None:
            size = pg.image_size(page.data)
            try:
                blocks = detect(page, size)
                if blocks is None:
                    skipped.append(no)
                    log(f"  {no:03d}: görsel modelden yanıt alınamadı, sonraki çalıştırmada denenecek")
                    continue
                translations = translate(blocks, prev_lines) if blocks else []
            except QuotaStop as e:
                stopped = str(e)
                log(f"  {no:03d}: kota bitti, duruluyor ({e})")
                break
            for b, t in zip(blocks, translations):
                b.translation = t
            record = page_record(page.name, size, blocks)
            _save_json(jpath, record)
        blocks = [TextBlock.from_json(d) for d in record["blocks"]]
        if not os.path.isfile(ppath):
            png = render(page.data, blocks)
            os.makedirs(os.path.dirname(ppath), exist_ok=True)
            with open(ppath, "wb") as f:
                f.write(png)
        prev_lines = [b.translation for b in blocks if b.translation] or prev_lines
        done += 1
        log(f"  {no:03d}: {len(blocks)} yazı")

    # Bütün seçili sayfalar hazırsa cilt dosyaları yazılır (yarım cilt CBZ olmaz).
    ready = all(os.path.isfile(os.path.join(out_dir, "pages", f"{index[id(p)]:03d}.png")) for p in chosen)
    cbz = None
    if ready and chosen:
        records = [_load_json(os.path.join(out_dir, "json", f"{index[id(p)]:03d}.json")) for p in chosen]
        _save_json(os.path.join(out_dir, "ceviri.json"), {"slug": slug, "sayfalar": records})
        images = []
        for p in chosen:
            n = index[id(p)]
            with open(os.path.join(out_dir, "pages", f"{n:03d}.png"), "rb") as f:
                images.append((f"{n:03d}.png", f.read()))
        cbz = os.path.join(out_dir, f"{slug}_tr.cbz")
        pg.write_cbz(images, cbz)
    return {"pages": len(chosen), "done": done, "skipped": skipped, "stopped": stopped, "cbz": cbz}


class QuotaStop(Exception):
    """Günlük kota bitti: çalıştırma temiz biçimde durur, ertesi gün kaldığı yerden sürer."""


def _real_backends(series_slug: str | None):
    from lib import gemini_client as gem
    from lib import groq_client as gc
    from lib import series as series_lib
    from mangalib import render as rd
    from mangalib import translate as tr
    from mangalib import vision

    vclients = gem.get_clients()
    tclients = gc.get_clients()
    if not vclients:
        raise SystemExit("GEMINI_API_KEY yok: görsel model olmadan çalışamaz.")
    if not tclients:
        raise SystemExit("GROQ_API_KEY_1 yok: çeviri yapılamaz.")
    memory = series_lib.apply_overlay({"characters": {}, "terms": {}},
                                      series_lib.load(series_slug) if series_slug else {})
    vkey, tkey = [0], [0]

    def detect(page, size):
        try:
            return vision.detect_blocks(page.data, page.mime, size, vclients, vkey)
        except gem.AllKeysExhausted as e:
            raise QuotaStop(str(e)) from e

    def translate(blocks, prev_lines):
        try:
            return tr.translate_page(blocks, tclients, tkey, memory, prev_lines)
        except gc.AllKeysLockedError as e:
            raise QuotaStop(f"Groq anahtarları kilitli ({e.wait_seconds}s)") from e

    font = rd.find_font()
    return detect, translate, lambda data, blocks: rd.render_page(data, blocks, font)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", help="CBZ/ZIP dosyası ya da sayfa görsellerinin klasörü")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--series", help="series/<seri>.json (adlar ve terimler romanlarla tutarlı olsun)")
    ap.add_argument("--pages", help="ör. 1-10,15 (deneme için)")
    ap.add_argument("--out")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if not args.slug.replace("-", "").isalnum():
        ap.error("slug yalnızca harf, rakam ve tire içermeli")
    out_dir = args.out or os.path.join("manga-out", args.slug)
    if args.dry_run:
        chosen = pg.select(pg.read_pages(args.src), args.pages)
        print(f"{args.slug}: {len(chosen)} sayfa seçildi: {', '.join(p.name for p in chosen[:10])}"
              + (" …" if len(chosen) > 10 else ""))
        return 0
    detect, translate, render = _real_backends(args.series)
    result = run(args.src, out_dir, args.slug, detect=detect, translate=translate,
                 render=render, page_spec=args.pages)
    print(f"{args.slug}: {result['done']}/{result['pages']} sayfa hazır"
          + (f", atlanan: {result['skipped']}" if result["skipped"] else "")
          + (f", durduruldu: {result['stopped']}" if result["stopped"] else "")
          + (f", CBZ: {result['cbz']}" if result["cbz"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
