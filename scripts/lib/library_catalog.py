"""
eptran — lib/library_catalog.py

eptran-library'nin kökündeki catalog.json'ı üretir: tüm serilerin index.json'larını
tek dosyada toplar. KOReader eklentisi ve başka okuyucular tek bir istekle (raw URL,
GitHub API kotası harcamadan) bütün kütüphaneyi görebilsin diye.

Kaynak her zaman serilerin kendi index.json'larıdır; catalog.json elle düzenlenmez,
her yayın adımında (library_promote.py, library_backfill.py) baştan yazılır. Bu yüzden
tekrar çalıştırmak zararsızdır.

Biçim:
  {
    "surum": 1,
    "repo": "dpentx/eptran-library",
    "seriler": [
      {"klasor": "kusuriya", "seri": "kusuriya", "ad": "...", "kisa_ad": "...",
       "ciltler": [{"slug": "knh-1", "baslik": "...", "yazar": "...", "bolum_sayisi": 34,
                    "epub": "https://...", "kapak": "kusuriya/knh-1/cover.jpg"}, ...]}
    ]
  }

"kapak" library köküne göre yoldur (yoksa null). "ozet", cildin ozet.json'undaki kısa özettir
(varsa; OPDS ve okuyucular kitap bilgisinde gösterir). Ciltler doğal sırayla dizilir
(knh-2, knh-11'den önce gelir).
"""
import json
import os

CATALOG_FILE = "catalog.json"
COVER_FILES = ("cover.jpg", "cover.png")
SUMMARY_FILE = "ozet.json"
SUMMARY_MAX = 800


from lib.library_publish import natural_key  # noqa: E402  (tek kaynak)


def _summary(path: str) -> str | None:
    """ozet.json'daki kısa özet (bkz. scripts/volume_summary.py); yoksa/bozuksa None."""
    try:
        with open(path, encoding="utf-8") as f:
            text = (json.load(f).get("kisa") or "").strip()
    except (OSError, ValueError, AttributeError):
        return None
    return text[:SUMMARY_MAX] or None


def _short_name(series_slug: str) -> str | None:
    """series/<seri>.json'daki kisa_ad (eptran repo kökünden çalışılırken); yoksa None."""
    try:
        from lib.epub_meta import _series_file
    except ImportError:
        return None
    value = _series_file(series_slug).get("kisa_ad")
    return value.strip() if isinstance(value, str) and value.strip() else None


def build_catalog(work_dir: str, repo: str) -> dict:
    series = []
    for name in sorted(os.listdir(work_dir)):
        if name.startswith("."):
            continue
        index_path = os.path.join(work_dir, name, "index.json")
        if not os.path.isfile(index_path):
            continue
        try:
            with open(index_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            print(f"  Uyarı: {index_path} okunamadı, katalogda atlandı: {e}")
            continue
        volumes = []
        for entry in data.get("ciltler") or []:
            slug = entry.get("slug") if isinstance(entry, dict) else None
            if not slug:
                continue
            cover = next((f"{name}/{slug}/{c}" for c in COVER_FILES
                          if os.path.isfile(os.path.join(work_dir, name, slug, c))), None)
            item = {**entry, "kapak": cover}
            summary = _summary(os.path.join(work_dir, name, slug, SUMMARY_FILE))
            if summary:
                item["ozet"] = summary
            volumes.append(item)
        volumes.sort(key=lambda v: natural_key(v["slug"]))
        entry = {"klasor": name, "seri": data.get("seri") or name,
                 "ad": data.get("ad") or name, "ciltler": volumes}
        # Epub'lara yazılan seri adı (series/<seri>.json "kisa_ad"): okuyucu eklentileri
        # (KOReader / Bookshelf) kendi kayıtlarını epub'larla aynı seri altında toplasın.
        short = _short_name(data.get("seri") or name)
        if short:
            entry["kisa_ad"] = short
        series.append(entry)
    return {"surum": 1, "repo": repo, "seriler": series}


def write_catalog(work_dir: str, repo: str) -> str:
    """catalog.json'ı work_dir'e yazar, yolunu döner."""
    path = os.path.join(work_dir, CATALOG_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(build_catalog(work_dir, repo), f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path
