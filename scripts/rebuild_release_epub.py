#!/usr/bin/env python3
"""
eptran — scripts/rebuild_release_epub.py

YAYIMLANMIŞ bir kitabın epub'ını (library Release) güncel kod ve library'deki güncel bölüm
metinleriyle yeniden üretip aynı adlı Release asset'inin üzerine yazar. Ne zaman gerekir: başlık
kuralları ya da çeviri düzeltmeleri sonradan değiştiğinde (epub_patch.py yalnızca bölüm gövdesini
yerinde değiştirir; içindekiler/başlıklar için tam yeniden ciltleme gerekir).

Girdiler: orijinal epub (eptran main: input/.originals/<slug>.epub — kitap merge olunca main'e
girer) + library main'deki <seri>/<slug>/NNN.txt (yayın biçimi; parse_chapter ikisini de okur).
Repo kökünden çalıştırılır.

  python scripts/rebuild_release_epub.py <slug> [--library-dir DIR] [--repo owner/repo]
                                          [--out YOL] [--no-upload]

Ortam: GH_TOKEN (library Release'ine yazabilen token; --no-upload ile gerekmez).
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from convert import build_epub, find_original_epub, load_txt_chapters  # noqa: E402

DEFAULT_LIBRARY_REPO = "dpentx/eptran-library"


def find_series_dir(library_dir: str, slug: str) -> str:
    """<library>/<seri>/<slug>/ klasörü (nokta öneklileri, ör. .golden, seri sayılmaz)."""
    hits = [p for p in glob.glob(os.path.join(library_dir, "*", slug))
            if os.path.isdir(p) and not os.path.basename(os.path.dirname(p)).startswith(".")]
    if not hits:
        raise SystemExit(f"Library'de '{slug}' klasörü yok ({library_dir}).")
    if len(hits) > 1:
        raise SystemExit(f"'{slug}' birden fazla seride var: {hits}")
    return hits[0]


def rebuild_epub(slug: str, library_dir: str, original_epub: str, out_path: str) -> str:
    """library'deki bölümlerden epub'ı yeniden üretir; out_path'i döner."""
    book_dir = find_series_dir(library_dir, slug)
    files = sorted(glob.glob(os.path.join(book_dir, "[0-9][0-9][0-9].txt")))
    if not files:
        raise SystemExit(f"{book_dir} içinde bölüm dosyası yok.")
    work = tempfile.mkdtemp(prefix="eptran-rebuild-")
    try:
        txt_dir = os.path.join(work, "output", slug)
        os.makedirs(txt_dir)
        for f in files:
            n = os.path.basename(f)[:3]
            shutil.copy(f, os.path.join(txt_dir, f"{n}_{slug}.txt"))
        chapters = load_txt_chapters(txt_dir)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        # Seri klasörünün adı seri slug'ıdır (library düzeni: <seri>/<slug>/).
        from lib.epub_meta import series_info
        series = series_info(slug, os.path.basename(os.path.dirname(book_dir)))
        build_epub(slug, chapters, original_epub, out_path, series=series)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out_path


def _clone_library(repo: str) -> str:
    tmp = tempfile.mkdtemp(prefix="eptran-lib-")
    token = os.environ.get("GH_TOKEN", "")
    url = (f"https://x-access-token:{token}@github.com/{repo}.git" if token
           else f"https://github.com/{repo}.git")
    subprocess.run(["git", "clone", "--quiet", "--depth", "1", url, tmp], check=True)
    return tmp


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--library-dir", help="yerel library klasörü (yoksa --repo klonlanır)")
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--out", help="çıktı yolu (varsayılan: <geçici>/<slug>_tr.epub)")
    ap.add_argument("--no-upload", action="store_true", help="Release'e yüklemeden yalnızca üret")
    args = ap.parse_args(argv)

    original = find_original_epub(args.slug)
    if not original:
        raise SystemExit(f"input/.originals/{args.slug}.epub yok (repo kökünden çalıştırdın mı? "
                         f"kitap main'e merge edilmiş olmalı).")
    lib_dir = args.library_dir or _clone_library(args.repo)
    out = args.out or os.path.join(tempfile.mkdtemp(prefix="eptran-epub-"), f"{args.slug}_tr.epub")
    rebuild_epub(args.slug, lib_dir, original, out)
    print(f"Epub üretildi: {out} ({os.path.getsize(out)} bayt)")
    if args.no_upload:
        return 0
    if os.path.basename(out) != f"{args.slug}_tr.epub":
        raise SystemExit("Release asset adı <slug>_tr.epub olmalı; --out dosya adını ona göre ver.")
    subprocess.run(["gh", "release", "upload", args.slug, out, "--clobber", "--repo", args.repo], check=True)
    print(f"Release '{args.slug}' ({args.repo}) epub'ı güncellendi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
