#!/usr/bin/env python3
"""
eptran — scripts/library_normalize.py

Yayımlanmış ciltleri bugünkü yayın kurallarına getirir (tek seferlik göç; tekrar çalıştırmak
zararsızdır, değişmeyen dosyaya dokunmaz):

  1. Türkçe tipografi (lib/typography.turkish): düz tırnak -> “ ” ‘ ’, ... -> …, -- -> —
  2. Ön/arka sayfa başlıkları: kaynaktaki başlık "Copyright", "Translator's Notes",
     "Character Profiles"... ise ilk satır bugünkü karşılığına çevrilir ("Telif Hakkı",
     "Çevirmen Notları", "Karakter Tanımları"). Eski ilk satır bir başlık takma adı değilse
     (ör. "Eczacı Günlükleri: Cilt 1") metnin ilk paragrafı olarak korunur. Kaynak başlıkları
     input/.originals/<slug>.epub'tan okunur; kaynak yoksa ya da bölüm sayısı tutmuyorsa bu
     adım o cilt için atlanır.

  3. Çok parçalı bölümler: "(Part Two)" -> "(İkinci Kısım)"; aynı cildin parçaları ilk parçanın
     Türkçe başlığını kullanır ("Haydut Köyü" / "Bantı Köyü" gibi farklar giderilir).

Varsayılan KURU çalıştırmadır (yalnızca rapor). --apply ile library main'e tek commit atılır;
--apply --pr ile yeniden/ dalına yazılıp PR açılır (metin değişikliği incelensin diye).
Sonrasında site için web-reingest.yml (ALL), epub'lar için rebuild-release-epub.yml çalıştırılır.
"""
import argparse
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import chapter_titles, typography  # noqa: E402
from lib.library_publish import DEFAULT_LIBRARY_REPO, _clone_url, _run  # noqa: E402
from lib.suggestions import _identity  # noqa: E402

NNN = re.compile(r"^(\d{3})\.txt$")


def source_titles(slug: str, originals_dir: str = "input/.originals"):
    path = os.path.join(originals_dir, f"{slug}.epub")
    if not os.path.isfile(path):
        return None
    from translate import extract_epub
    chapters, _, _ = extract_epub(path)
    return [c["title"] for c in chapters]


def fix_title(text: str, source_title: str) -> str:
    generic = chapter_titles.generic_title(source_title or "")
    if not generic:
        return text
    first, sep, rest = text.partition("\n")
    first = first.strip()
    if first == generic:
        return text
    body = rest.lstrip("\n")
    if first and not chapter_titles.is_generic_title_line(generic, first):
        body = f"{first}\n\n{body}" if body else first
    return f"{generic}\n\n{body}"


def fix_parts(text: str, source_title: str, known: dict) -> str:
    """Çok parçalı bölüm başlığını "(İkinci Kısım)" biçimine getirir; aynı cildin parçalarında
    ilk parçanın Türkçe başlığını kullanır (bkz. chapter_titles.fix_part_marker)."""
    first, sep, rest = text.partition("\n")
    if chapter_titles.parse(first) is None or chapter_titles.parse(source_title or "") is None:
        return text
    new_first = chapter_titles.normalize_title(first, source_title, known)
    return new_first + sep + rest if new_first != first.strip() else text


def normalize_text(text: str, source_title: str = None, known: dict = None) -> str:
    out = fix_title(text, source_title) if source_title else text
    if source_title and known is not None:
        out = fix_parts(out, source_title, known)
    out = typography.turkish(out)
    return out if out.endswith("\n") else out + "\n"


def normalize_library(work: str, originals_dir: str = "input/.originals"):
    """Döner: [(yol, eski, yeni)] değişen dosyalar."""
    changes = []
    for series in sorted(os.listdir(work)):
        sdir = os.path.join(work, series)
        if series.startswith(".") or not os.path.isfile(os.path.join(sdir, "index.json")):
            continue
        for slug in sorted(os.listdir(sdir)):
            bdir = os.path.join(sdir, slug)
            if not os.path.isdir(bdir):
                continue
            files = sorted(f for f in os.listdir(bdir) if NNN.match(f))
            if not files:
                continue
            titles = source_titles(slug, originals_dir)
            if titles is not None and len(titles) != len(files):
                print(f"  {slug}: kaynak {len(titles)} / library {len(files)} bölüm; başlık adımı atlandı.")
                titles = None
            known = {}
            for i, f in enumerate(files):
                p = os.path.join(bdir, f)
                with open(p, encoding="utf-8") as fh:
                    old = fh.read()
                new = normalize_text(old, titles[i] if titles else None, known)
                if new != old:
                    changes.append((os.path.relpath(p, work), old, new))
    return changes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--pr", action="store_true",
                    help="main'e doğrudan yazmak yerine yeniden/ dalına yazıp PR aç (birleşince site ve "
                         "epub apply-suggestions.yml ile güncellenir)")
    ap.add_argument("--library-dir", default=None, help="klonlamak yerine bu kopyada çalış (test)")
    args = ap.parse_args(argv)
    tmp = tempfile.mkdtemp(prefix="eptran-normalize-")
    try:
        work = args.library_dir or os.path.join(tmp, "lib")
        if not args.library_dir:
            _run(["git", "clone", "--quiet", "--depth", "1", _clone_url(args.repo), work])
        changes = normalize_library(work)
        titles = [(p, o.split("\n", 1)[0], n.split("\n", 1)[0]) for p, o, n in changes
                  if o.split("\n", 1)[0].strip() != typography.turkish(n.split("\n", 1)[0]).strip()
                  and o.split("\n", 1)[0].strip() != n.split("\n", 1)[0].strip()]
        print(f"{len(changes)} dosya değişecek.")
        for p, o, n in titles:
            print(f"  başlık {p}: {o!r} -> {n!r}")
        if not args.apply or not changes:
            if not args.apply:
                print("Kuru çalıştırma: hiçbir şey yazılmadı (--apply ile uygula).")
            return 0
        for p, _, new in changes:
            with open(os.path.join(work, p), "w", encoding="utf-8") as f:
                f.write(new)
        name, mail = _identity()
        message = f"Yayın kuralları: tipografi, ön/arka sayfa ve çok parçalı bölüm başlıkları ({len(changes)} dosya)"
        if args.pr:
            from datetime import datetime, timezone
            from lib.library_publish import _gh
            branch = "yeniden/normalize-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            _run(["git", "checkout", "--quiet", "-B", branch], cwd=work)
        _run(["git", "add", "-A"], cwd=work)
        _run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "--quiet",
              "-m", message], cwd=work)
        if args.pr:
            _run(["git", "push", "--quiet", "origin", f"{branch}:{branch}"], cwd=work)
            books = sorted({p.split("/")[1] for p, _, _ in changes})
            body = "\n".join(
                [f"Yayımlı metinler bugünkü yayın kurallarına getirildi ({len(changes)} dosya).", ""]
                + ["Başlık değişiklikleri:"] + [f"- `{p}`: {o!r} → {n!r}" for p, o, n in titles]
                + ["", "Birleşince site bu bölümleri yeniden okur ve epub'larda bölümler yerinde güncellenir "
                       "(apply-suggestions.yml). İçindekiler listesindeki başlıklar için şu ciltleri "
                       "rebuild-release-epub.yml ile yeniden ciltle: " + ", ".join(books)])
            url = _gh(["pr", "create", "--repo", args.repo, "--base", "main", "--head", branch,
                       "--title", message, "--body", body]).strip().splitlines()[-1]
            print(f"PR açıldı: {url}")
            return 0
        _run(["git", "push", "--quiet", "origin", "HEAD:main"], cwd=work)
        print("library main'e gönderildi. Şimdi: web-reingest.yml (ALL) ve rebuild-release-epub.yml.")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
