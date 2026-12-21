#!/usr/bin/env python3
"""
eptran — scripts/web_reingest.py

Okuyucu sitesine library ana dalındaki ciltleri yeniden okutur (POST /api/ingest-library).
Ne zaman: sitenin bir cilt için library'den geri kaldığı her durumda (elle düzeltme, site
tarafında bir alanın sonradan eklenmesi gibi). Başlık ve kapağa dokunmaz; bölümleri ve
yayın durumunu günceller. Seri klasörü library'deki catalog.json'dan bulunur.

  python scripts/web_reingest.py knh-1 knh-11        # belirli ciltler
  python scripts/web_reingest.py --all               # catalog.json'daki bütün ciltler

Ortam: WEB_INGEST_URL, WEB_INGEST_SECRET, LIBRARY_REPO (ops.).
"""
import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib.library_publish import DEFAULT_LIBRARY_REPO  # noqa: E402
from lib.suggestions import WebClient  # noqa: E402


def load_catalog(repo: str) -> dict:
    url = f"https://raw.githubusercontent.com/{repo}/main/catalog.json"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def series_map(catalog: dict) -> dict:
    """cilt slug'ı -> seri klasörü."""
    out = {}
    for s in catalog.get("seriler") or []:
        for v in s.get("ciltler") or []:
            if v.get("slug"):
                out[v["slug"]] = s.get("klasor") or s.get("seri")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slugs", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    args = ap.parse_args(argv)

    url, secret = os.environ.get("WEB_INGEST_URL"), os.environ.get("WEB_INGEST_SECRET")
    if not url or not secret:
        print("WEB_INGEST_URL / WEB_INGEST_SECRET tanımlı değil.")
        return 1
    mapping = series_map(load_catalog(args.repo))
    slugs = sorted(mapping) if args.all else args.slugs
    if not slugs:
        print("Cilt verilmedi (ya da --all).")
        return 1
    web = WebClient(url, secret)
    errors = 0
    for slug in slugs:
        series = mapping.get(slug)
        if not series:
            print(f"{slug}: catalog.json'da yok, atlandı.")
            errors += 1
            continue
        try:
            print(f"{slug}: {web.ingest_library(series, slug, slug, 'main')}")
        except Exception as e:
            print(f"{slug}: HATA {e}")
            errors += 1
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
