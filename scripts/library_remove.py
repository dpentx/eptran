#!/usr/bin/env python3
"""
eptran — scripts/library_remove.py

Bir cildi kütüphaneden TAMAMEN kaldırır (ör. yeniden çevrilecekse):

  1. library main: <seri>/<slug>/ klasörü, <seri>/index.json girdisi; catalog.json yenilenir.
     Serinin son cildiyse index.json da silinir.
  2. library Release'i (draft ya da yayımlı) ve etiketi.
  3. library staging/<slug> dalı (varsa).
  4. Okuyucu sitesindeki kitap (WEB_INGEST_URL/SECRET varsa; /api/purge, öneriler dahil).

eptran'daki output/<slug> ve input/.originals/<slug>.epub'a DOKUNMAZ (cleanup.yml'nin işi).
Olmayan parçalar sessizce atlanır; tekrar çalıştırmak zararsızdır. --dry-run ne yapılacağını
yazar, hiçbir şeyi değiştirmez.

  python scripts/library_remove.py knh-13 knh-14 [--dry-run] [--no-web]

Ortam: GH_TOKEN (library'ye yazma), LIBRARY_REPO (ops.), WEB_INGEST_URL / WEB_INGEST_SECRET (ops.).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib.library_catalog import write_catalog  # noqa: E402
from lib.library_publish import DEFAULT_LIBRARY_REPO, _clone_url, _gh_ok, _run, _slug  # noqa: E402


def remove_from_tree(work: str, slug: str) -> list:
    """Çalışma kopyasından cildi kaldırır; yapılanların listesini döner."""
    done = []
    for series in sorted(os.listdir(work)):
        if series.startswith(".") or not os.path.isdir(os.path.join(work, series)):
            continue
        cilt = os.path.join(work, series, slug)
        if os.path.isdir(cilt):
            shutil.rmtree(cilt)
            done.append(f"{series}/{slug}/ silindi")
        index_path = os.path.join(work, series, "index.json")
        if not os.path.isfile(index_path):
            continue
        with open(index_path, encoding="utf-8") as f:
            index = json.load(f)
        vols = index.get("ciltler") or []
        kept = [c for c in vols if c.get("slug") != slug]
        if len(kept) == len(vols):
            continue
        if kept:
            index["ciltler"] = kept
            with open(index_path, "w", encoding="utf-8") as f:
                json.dump(index, f, ensure_ascii=False, indent=2)
                f.write("\n")
            done.append(f"{series}/index.json girdisi silindi")
        else:
            os.remove(index_path)
            done.append(f"{series}/index.json silindi (serinin son cildiydi)")
    return done


def purge_web(slugs: list) -> None:
    url = os.environ.get("WEB_INGEST_URL")
    secret = os.environ.get("WEB_INGEST_SECRET")
    if not url or not secret:
        print("WEB_INGEST_URL/SECRET yok, site atlandı.")
        return
    base = url.rstrip("/")
    if base.endswith("/api/ingest"):
        base = base[: -len("/api/ingest")]
    req = urllib.request.Request(
        base + "/api/purge", data=json.dumps({"sourceKeys": slugs}).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            print(f"site: {resp.read().decode('utf-8', 'replace')[:300]}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"site /api/purge HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slugs", nargs="+")
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-web", action="store_true", help="okuyucu sitesine dokunma")
    args = ap.parse_args(argv)
    slugs = [_slug(s) for s in args.slugs]

    tmp = tempfile.mkdtemp(prefix="eptran-remove-")
    try:
        work = os.path.join(tmp, "lib")
        _run(["git", "clone", "--quiet", _clone_url(args.repo), work])

        # 1) Ağaç
        for slug in slugs:
            for line in remove_from_tree(work, slug) or ["library main'de yok"]:
                print(f"{slug}: {line}")
        write_catalog(work, args.repo)
        changed = _run(["git", "status", "--porcelain"], cwd=work)
        if changed and not args.dry_run:
            name = _run(["git", "config", "user.name"], check=False) or "eptran-bot"
            mail = _run(["git", "config", "user.email"], check=False) or "eptran-bot@users.noreply.github.com"
            _run(["git", "add", "-A"], cwd=work)
            _run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "--quiet",
                  "-m", f"{', '.join(slugs)}: kütüphaneden kaldırıldı"], cwd=work)
            _run(["git", "push", "--quiet", "origin", "HEAD"], cwd=work)
            print("library main güncellendi.")

        # 2) Release + etiket, 3) staging dalı
        for slug in slugs:
            if _gh_ok(["release", "view", slug, "--repo", args.repo]):
                print(f"{slug}: Release siliniyor")
                if not args.dry_run:
                    _run(["gh", "release", "delete", slug, "--repo", args.repo, "--yes", "--cleanup-tag"])
            else:
                print(f"{slug}: Release yok")
            # Draft Release'in etiketi olmayabilir; tek başına kalmış etiketi de temizle.
            if _run(["git", "ls-remote", "--tags", "origin", f"refs/tags/{slug}"], cwd=work, check=False):
                print(f"{slug}: etiket siliniyor")
                if not args.dry_run:
                    _run(["git", "push", "--quiet", "origin", "--delete", f"refs/tags/{slug}"], cwd=work, check=False)
            if _run(["git", "ls-remote", "--heads", "origin", f"staging/{slug}"], cwd=work, check=False):
                print(f"{slug}: staging/{slug} dalı siliniyor")
                if not args.dry_run:
                    _run(["git", "push", "--quiet", "origin", "--delete", f"staging/{slug}"], cwd=work)

        # 4) Site
        if not args.no_web:
            if args.dry_run:
                print(f"site: {slugs} kaldırılacaktı")
            else:
                purge_web(slugs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("Tamam.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(f"HATA: {e}")
        sys.exit(1)
