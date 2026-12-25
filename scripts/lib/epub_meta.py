"""
eptran — lib/epub_meta.py

Epub'a yazılacak SERİ bilgisi: ad ve cilt numarası (bkz. convert.build_epub). Okuyucular
(KOReader, Calibre, Apple Books...) ciltleri bununla tek seri altında, doğru sırada gruplar.

Ad: series/<seri>.json'daki "kisa_ad" (okuyucu kitaplığında görünen kısa ad), yoksa "series"
(uzun görünen ad), o da yoksa seri slug'ı. Cilt: önce verilen numara (Gemini ön tanıma
status.json'a "volume" yazar), yoksa kitap slug'ının sonundaki sayı (knh-13 -> 13).
"""
import json
import os
import re

SERIES_DIR = "series"


def _series_file(series_slug: str) -> dict:
    safe = "".join(c for c in (series_slug or "") if c.isalnum() or c in "-_")
    if not safe:
        return {}
    try:
        # EPTRAN_SERIES_DIR: kitap dalında main'deki güncel seri dosyası (bkz. lib/series.py).
        folder = os.environ.get("EPTRAN_SERIES_DIR") or SERIES_DIR
        with open(os.path.join(folder, f"{safe}.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def volume_from_slug(book_slug: str):
    m = re.search(r"(\d+)$", book_slug or "")
    return int(m.group(1)) if m else None


def series_info(book_slug: str, series_slug: str | None, volume=None) -> dict | None:
    """{"name": ..., "index": int|None}; seri bilinmiyorsa None."""
    if not series_slug:
        return None
    data = _series_file(series_slug)
    name = data.get("kisa_ad") or data.get("series") or series_slug
    if not isinstance(volume, int) or isinstance(volume, bool):
        volume = volume_from_slug(book_slug)
    return {"name": str(name).strip(), "index": volume}
