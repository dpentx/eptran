"""
eptran — lib/previous_volume.py

CİLTLER ARASI BAĞLAM: yeni bir cilt çevrilmeye başlarken aynı serinin library'de yayımlanmış
bir ÖNCEKİ cildini bulur ve onun özetini (ozet.json) ile çeviri hafızasını (hafiza.json) getirir.

  * Özet modele "önceki ciltte ne oldu" bağlamı olarak verilir (kısa sürüm; Groq TPM dar).
  * Hafızadaki karakter/terim karşılıkları yeni cildin hafızasına BİNDİRİLİR: önceki ciltte
    "Jade Pavilion -> Yeşim Köşkü" dendiyse yeni cilt bunu kendi tahminiyle değiştiremez.
    Öncelik: seri dosyası (series/<seri>.json) > önceki cilt > kitabın kendi öğrendikleri.

Önceki cilt = aynı seride numarası bu ciltten KÜÇÜK olan en büyük yayımlı cilt (knh-13 için
knh-12; knh-12 yoksa knh-11). Bilgi library'nin public raw adreslerinden okunur; ağ hatası,
eksik dosya ya da seri/cilt bilinmiyorsa None döner (FAIL-SOFT: çeviri yine başlar).

ozet.json ve hafiza.json kitap yayımlanırken üretilir (scripts/volume_summary.py,
lib/library_publish.py); eski ciltler için volume-summary.yml ile elle üretilir.
Kitap başlarken yüklenir (load), her bölümün başında tazelenir (refresh).
"""
import json
import os
import re
import urllib.request

DEFAULT_LIBRARY_REPO = "dpentx/eptran-library"
SUMMARY_FILE = "ozet.json"
MEMORY_FILE = "hafiza.json"
MAX_SHORT_CHARS = 700
# Yalnızca bozuk/şişmiş dosyaya karşı güvenlik sınırı. Hafızada önce serinin ortak kayıtları, EN SONDA
# o ciltte yeni öğrenilenler durur: sınır 80 iken tam da taşınması gerekenler kesiliyordu (Shisui 107.,
# Whiteblossom 282. sıradaydı). İsteme token yükü yok: yalnızca parçada geçen kayıtlar gönderilir
# (lib/memory.relevant_entries).
MAX_ENTRIES = 1000


def _num(slug: str):
    m = re.search(r"(\d+)$", slug or "")
    return int(m.group(1)) if m else None


def _get_json(url: str, timeout: int = 20):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def find_previous(catalog: dict, series_folder: str, volume: int):
    """catalog.json'dan aynı serideki en yakın önceki cildin slug'ı (yoksa None)."""
    best, best_n = None, None
    for s in (catalog or {}).get("seriler") or []:
        if s.get("klasor") != series_folder:
            continue
        for v in s.get("ciltler") or []:
            n = _num(v.get("slug", ""))
            if n is not None and n < volume and (best_n is None or n > best_n):
                best, best_n = v["slug"], n
    return best


def _clip_map(d) -> dict:
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                out[k.strip()] = v.strip()
            if len(out) >= MAX_ENTRIES:
                break
    return out


def load(series_folder: str, book_slug: str, volume=None, repo: str = None, fetch=_get_json):
    """status.json'a yazılacak {"slug", "ozet", "characters", "terms"} ya da None."""
    if not series_folder:
        return None
    volume = volume if isinstance(volume, int) else _num(book_slug)
    if not volume:
        return None
    repo = repo or os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO
    raw = f"https://raw.githubusercontent.com/{repo}/main"
    prev = find_previous(fetch(f"{raw}/catalog.json"), series_folder, volume)
    if not prev:
        return None
    summary = fetch(f"{raw}/{series_folder}/{prev}/{SUMMARY_FILE}") or {}
    memory = fetch(f"{raw}/{series_folder}/{prev}/{MEMORY_FILE}") or {}
    short = summary.get("kisa") if isinstance(summary.get("kisa"), str) else ""
    out = {"slug": prev, "ozet": short.strip()[:MAX_SHORT_CHARS],
           "characters": _clip_map(memory.get("characters")), "terms": _clip_map(memory.get("terms"))}
    if not (out["ozet"] or out["characters"] or out["terms"]):
        return None
    return out


def refresh(current, series_folder: str, book_slug: str, volume=None, **kw):
    """Çeviri sürerken bağlamı tazeler (her bölümün başında, queue_worker.py). Döner: kullanılacak bağlam.

    Bağlam eskiden yalnızca kitap başlarken alınıyordu; bir cildin çevirisi günler sürdüğü için arada
    yayımlanan daha yakın cilt ya da düzeltilen hafıza görülmüyordu (knh-5, knh-04'ün yayımlanmasından
    45 dakika önce başladığı için knh-3'ün bağlamıyla çevrildi). Ulaşılamayan ya da eksik gelen veri
    eldekini hiçbir zaman silmez, katalog geri giderse eski (daha uzak) cilde dönülmez."""
    current = current or None
    new = load(series_folder, book_slug, volume, **kw)
    if not new:
        return current
    if current:
        old_n, new_n = _num(current.get("slug", "")), _num(new["slug"])
        if new_n is not None and old_n is not None and new_n < old_n:
            return current
        same = new["slug"] == current.get("slug")
        if not same and not (new["characters"] or new["terms"]):
            return current      # yeni cildin hafızası alınamadı: sonraki bölümde yeniden denenir
        if same:
            for key in ("ozet", "characters", "terms"):
                new[key] = new[key] or current.get(key) or ("" if key == "ozet" else {})
    return new
