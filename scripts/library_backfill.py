#!/usr/bin/env python3
"""
eptran — scripts/library_backfill.py

eptran-library düzeninden ÖNCE bitmiş, hâlâ eptran main'deki output/<slug>/ altında duran
kitapları kütüphaneye taşır. Her kitap için:

  1. output/<slug>/*.txt -> library main'de <seri>/<slug>/NNN.txt (yayın biçimi, bkz.
     lib/chapter_format.py) + cover.jpg + <seri>/index.json girdisi.
  2. Epub'ı GÜNCEL kodla (başlık kuralları dahil) orijinalden yeniden üretir ve library'de
     yayımlanmış bir Release'e koyar (etiket = slug, asset = <slug>_tr.epub). Eski
     output/<slug>/<slug>_tr.epub kullanılmaz: o, başlık kuralları gelmeden üretildi.
  3. catalog.json'ı yeniler (bkz. lib/library_catalog.py).
  4. WEB_INGEST_URL/SECRET tanımlıysa kitabı okuyucu sitesine yeniden gönderir (site
     bölüm sırası library ile aynı kalsın; öneriler NNN = index+1 kuralına dayanır).

Güvenlik: library'de zaten olan bir kitaba --force verilmeden DOKUNULMAZ (library artık
o kitabın asıl kaynağıdır; okuyucu düzeltmeleri orada birikmiş olabilir). --dry-run hiçbir
yere yazmaz, yalnızca epub üretir ve bölüm başlıklarını listeler.

  python scripts/library_backfill.py knh-13 knh-14 knh-15 [--series kusuriya]
                                     [--dry-run] [--force] [--out-dir DIR]

Repo kökünden çalıştırılır. Ortam: GH_TOKEN (library'ye yazma), LIBRARY_REPO (ops.),
WEB_INGEST_URL / WEB_INGEST_SECRET (ops.).
"""
import argparse
import glob
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from convert import build_epub, find_original_epub, get_book_metadata, load_txt_chapters  # noqa: E402
from lib.library_catalog import natural_key, write_catalog  # noqa: E402
from lib.library_publish import (  # noqa: E402
    DEFAULT_LIBRARY_REPO, _clone_url, _gh, _gh_ok, _load_index, _run, _series_display_name, _slug,
)

MAX_PUSH_ATTEMPTS = 3


def detect_series(slug: str, series_dir: str = "series") -> str | None:
    """series/<ad>.json'lardan book_prefix'i slug'a uyan seriyi bulur (knh-13 -> kusuriya)."""
    for path in sorted(glob.glob(os.path.join(series_dir, "*.json"))):
        if path.endswith(".suggested.json"):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                prefix = json.load(f).get("book_prefix")
        except (OSError, ValueError):
            continue
        if isinstance(prefix, str) and prefix and slug.startswith(prefix + "-"):
            return os.path.splitext(os.path.basename(path))[0]
    return None


def english_titles(chapters: list) -> list:
    """pr_check'in kuralıyla İngilizce görünen bölüm başlıkları (eski çıktılarda sık)."""
    from pr_check import _english_looking_title
    return [c["title"] for c in chapters if _english_looking_title(c["title"])]


def prepare_book(slug: str, out_dir: str, series: str | None = None) -> dict:
    """Bölümleri okur ve epub'ı güncel kodla üretir. Hiçbir yere yazmaz (out_dir hariç)."""
    src_dir = os.path.join("output", slug)
    if not os.path.isdir(src_dir):
        raise RuntimeError(f"{src_dir} yok")
    original = find_original_epub(slug)
    if not original:
        raise RuntimeError(f"input/.originals/{slug}.epub yok")
    chapters = load_txt_chapters(src_dir)
    if not chapters:
        raise RuntimeError(f"{src_dir} içinde bölüm yok")
    title, author = get_book_metadata(slug, original)
    epub_path = os.path.join(out_dir, slug, f"{slug}_tr.epub")
    from lib.epub_meta import series_info
    build_epub(slug, chapters, original, epub_path, series=series_info(slug, series))
    return {"slug": slug, "chapters": chapters, "title": title, "author": author,
            "epub": epub_path}


def write_book(work: str, series: str, book: dict, epub_url: str) -> None:
    """Library çalışma kopyasına cilt klasörünü, kapağı ve index girdisini yazar."""
    slug = book["slug"]
    cilt_dir = os.path.join(work, series, slug)
    shutil.rmtree(cilt_dir, ignore_errors=True)
    os.makedirs(cilt_dir)
    for i, ch in enumerate(book["chapters"], start=1):
        # Yayın biçimi: chapter_format.to_published ile aynı çıktı.
        with open(os.path.join(cilt_dir, f"{i:03d}.txt"), "w", encoding="utf-8") as f:
            f.write(f"{ch['title']}\n\n{ch['body']}\n")
    try:
        from lib.cover import save_cover
        save_cover(slug, cilt_dir)
    except Exception as e:
        print(f"  Uyarı: {slug} kapağı atlandı: {e}")

    index_path = os.path.join(work, series, "index.json")
    index = _load_index(index_path, series)
    name = _series_display_name(series)
    if name:
        index["ad"] = name
    entry = {"slug": slug, "baslik": book["title"], "yazar": book["author"],
             "bolum_sayisi": len(book["chapters"]), "epub": epub_url}
    index["ciltler"] = sorted(
        [c for c in index["ciltler"] if c.get("slug") != slug] + [entry],
        key=lambda c: natural_key(c.get("slug", "")))
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
        f.write("\n")


def publish_release(repo: str, book: dict) -> str:
    """Release'i yayımlanmış olarak oluşturur ya da epub'ı üzerine yazar; asset URL'si."""
    tag = book["slug"]
    if _gh_ok(["release", "view", tag, "--repo", repo]):
        _gh(["release", "upload", tag, book["epub"], "--clobber", "--repo", repo])
        _gh(["release", "edit", tag, "--draft=false", "--repo", repo])
    else:
        _gh(["release", "create", tag, book["epub"], "--repo", repo,
             "--title", book["title"], "--notes", f"Otomatik yayın: {book['title']}"])
    return f"https://github.com/{repo}/releases/download/{tag}/{os.path.basename(book['epub'])}"


def library_has(work: str, slug: str) -> bool:
    return any(os.path.isfile(os.path.join(work, d, slug, "001.txt"))
               for d in os.listdir(work) if not d.startswith("."))


def commit_and_push(work: str, message: str) -> bool:
    name = _run(["git", "config", "user.name"], check=False) or "eptran-bot"
    mail = _run(["git", "config", "user.email"], check=False) or "eptran-bot@users.noreply.github.com"
    _run(["git", "add", "-A"], cwd=work)
    if not _run(["git", "status", "--porcelain"], cwd=work):
        print("  library: değişiklik yok.")
        return False
    _run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}",
          "commit", "--quiet", "-m", message], cwd=work)
    _run(["git", "push", "--quiet", "origin", "HEAD"], cwd=work)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slugs", nargs="+")
    ap.add_argument("--series", help="library seri klasörü (yoksa series/*.json book_prefix'ten)")
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="library'de olan kitabı da yeniden yaz")
    ap.add_argument("--allow-english", action="store_true",
                    help="İngilizce görünen bölüm başlıklarına rağmen yayımla")
    ap.add_argument("--out-dir", help="üretilen epub'ların klasörü (varsayılan geçici)")
    args = ap.parse_args(argv)

    slugs = [_slug(s) for s in args.slugs]
    out_dir = args.out_dir or tempfile.mkdtemp(prefix="eptran-backfill-")
    tmp = tempfile.mkdtemp(prefix="eptran-backfill-lib-")
    failed = []
    try:
        work = None
        if not args.dry_run:
            work = os.path.join(tmp, "lib")
            _run(["git", "clone", "--quiet", _clone_url(args.repo), work])

        for slug in slugs:
            print(f"== {slug}")
            try:
                series = args.series or detect_series(slug)
                if not series:
                    raise RuntimeError("seri bulunamadı (--series ver)")
                if work and library_has(work, slug) and not args.force:
                    print("  library'de zaten var, atlandı (--force ile yeniden yazılır).")
                    continue
                book = prepare_book(slug, out_dir, series)
                print(f"  seri={series} başlık={book['title']!r} bölüm={len(book['chapters'])}")
                for i, ch in enumerate(book["chapters"], start=1):
                    print(f"    {i:03d}  {ch['title']}")
                print(f"  epub: {book['epub']} ({os.path.getsize(book['epub'])} bayt)")
                english = english_titles(book["chapters"])
                if english and not args.allow_english:
                    raise RuntimeError(f"{len(english)} başlık İngilizce görünüyor: {english[:5]} "
                                       f"(output/{slug} dosyalarını düzelt ya da --allow-english)")
                if args.dry_run:
                    continue

                epub_url = publish_release(args.repo, book)
                print(f"  Release yayımda: {epub_url}")

                for attempt in range(1, MAX_PUSH_ATTEMPTS + 1):
                    try:
                        _run(["git", "fetch", "--quiet", "origin"], cwd=work)
                        _run(["git", "reset", "--quiet", "--hard", "origin/HEAD"], cwd=work)
                        write_book(work, series, book, epub_url)
                        write_catalog(work, args.repo)
                        commit_and_push(work, f"{slug}: kütüphaneye alındı (eski çıktıdan)")
                        break
                    except RuntimeError as e:
                        if attempt == MAX_PUSH_ATTEMPTS:
                            raise
                        print(f"  push denemesi {attempt} başarısız, yeniden: {e}")

                if os.environ.get("WEB_INGEST_URL") and os.environ.get("WEB_INGEST_SECRET"):
                    from lib.web_ingest import push_book
                    push_book(slug, book["chapters"], book["title"], book["author"])
                else:
                    print("  WEB_INGEST_URL/SECRET yok, siteye gönderim atlandı.")
            except Exception as e:
                failed.append(slug)
                print(f"  HATA ({slug}): {e}")

        if work and not failed:
            # Hiç kitap yazılmasa bile kataloğun var olduğundan emin ol.
            _run(["git", "fetch", "--quiet", "origin"], cwd=work)
            _run(["git", "reset", "--quiet", "--hard", "origin/HEAD"], cwd=work)
            write_catalog(work, args.repo)
            commit_and_push(work, "catalog.json güncellendi")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failed:
        print(f"Başarısız: {', '.join(failed)}")
        return 1
    print("Tamam.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
