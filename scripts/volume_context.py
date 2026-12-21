#!/usr/bin/env python3
"""
eptran — scripts/volume_context.py

YAYIMLANMIŞ ciltler için ciltler arası bağlam dosyalarını library'ye yazar (yeni ciltlerde
bunu convert.yml kendisi yapar):

  * <seri>/<slug>/ozet.json   — volume_summary.py ile (tek Gemini isteği / cilt)
  * <seri>/<slug>/hafiza.json — kitabın çeviri hafızası (karakter/terim karşılıkları). Eski
    kitaplarda memory.json eptran main'in output/<slug>/ klasöründeydi ve oradan silindi;
    git geçmişinden geri okunur (repo fetch-depth: 0 ile klonlanmış olmalı).

Var olan dosyaya --force olmadan dokunulmaz. Repo kökünden çalıştırılır.

  python scripts/volume_context.py knh-1 knh-11 knh-12 knh-15 [--force] [--dry-run]

Ortam: GH_TOKEN (library'ye yazma), GEMINI_API_KEY..., LIBRARY_REPO (ops.).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import volume_summary  # noqa: E402
from lib.library_publish import DEFAULT_LIBRARY_REPO, _clone_url, _run, _slug  # noqa: E402
from lib.library_catalog import write_catalog  # noqa: E402


def memory_from_history(slug: str) -> dict | None:
    """output/<slug>/memory.json'ın eptran geçmişindeki son hâli (karakter/terim/stil)."""
    path = f"output/{slug}/memory.json"
    raw = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    else:
        sha = subprocess.run(["git", "log", "-1", "--format=%H", "--diff-filter=D", "--", path],
                             capture_output=True, text=True).stdout.strip()
        if sha:
            proc = subprocess.run(["git", "show", f"{sha}^:{path}"], capture_output=True, text=True)
            raw = proc.stdout if proc.returncode == 0 else None
    if not raw:
        return None
    try:
        m = json.loads(raw)
    except ValueError:
        return None
    slim = {k: m.get(k) for k in ("characters", "terms", "style_notes") if m.get(k)}
    return slim or None


def _missing_summaries(work: str) -> list:
    """index.json'larda yayımlı olup ozet.json'u olmayan ciltler (doğal sırada)."""
    from lib.library_catalog import natural_key
    out = []
    for name in sorted(os.listdir(work)):
        index = os.path.join(work, name, "index.json")
        if name.startswith(".") or not os.path.isfile(index):
            continue
        try:
            with open(index, encoding="utf-8") as f:
                volumes = json.load(f).get("ciltler") or []
        except (OSError, ValueError):
            continue
        for v in volumes:
            slug = v.get("slug") if isinstance(v, dict) else None
            if slug and os.path.isdir(os.path.join(work, name, slug)) \
                    and not os.path.isfile(os.path.join(work, name, slug, "ozet.json")):
                out.append(slug)
    return sorted(out, key=natural_key)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slugs", nargs="+")
    ap.add_argument("--repo", default=os.environ.get("LIBRARY_REPO") or DEFAULT_LIBRARY_REPO)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    llm = volume_summary._default_llm()
    if llm is None:
        print("Uyarı: Gemini anahtarı yok; yalnızca hafiza.json yazılacak.")
    tmp = tempfile.mkdtemp(prefix="eptran-context-")
    try:
        work = os.path.join(tmp, "lib")
        _run(["git", "clone", "--quiet", _clone_url(args.repo), work])
        slugs = [_slug(s) for s in args.slugs]
        if slugs == ["missing"]:
            # Zamanlanmış çalıştırma: özeti olmayan bütün yayımlı ciltler (Gemini kotası dolduğu
            # gün üretilemeyenler ertesi gün kendiliğinden tamamlanır).
            slugs = _missing_summaries(work)
            print(f"Özeti eksik ciltler: {', '.join(slugs) or '-'}")
            if not slugs:
                return 0
        asked = 0
        for slug in slugs:
            book_dir = volume_summary._find_library_book(work, slug)
            if not book_dir:
                print(f"{slug}: library'de yok, atlandı.")
                continue
            summary_path = os.path.join(book_dir, "ozet.json")
            if llm and (args.force or not os.path.exists(summary_path)):
                files = sorted(f for f in os.listdir(book_dir) if f[:3].isdigit() and f.endswith(".txt"))
                # Bir cilt ~50-60K girdi token'ı; ücretsiz katmanın dakikalık girdi sınırı (250K)
                # arka arkaya çağrılarda yeniden denemelerle aşılıyordu. Ciltler arasında bir dakika bekle.
                if asked:
                    time.sleep(65)
                asked += 1
                result = volume_summary.summarize(slug, [os.path.join(book_dir, f) for f in files], llm)
                if result:
                    with open(summary_path, "w", encoding="utf-8") as f:
                        json.dump(result, f, ensure_ascii=False, indent=2)
                        f.write("\n")
                    print(f"{slug}: özet ({len(result['kisa'].split())} kelime): {result['kisa'][:160]}…")
            memory_path = os.path.join(book_dir, "hafiza.json")
            if args.force or not os.path.exists(memory_path):
                mem = memory_from_history(slug)
                if mem:
                    with open(memory_path, "w", encoding="utf-8") as f:
                        json.dump(mem, f, ensure_ascii=False, indent=2)
                        f.write("\n")
                    print(f"{slug}: hafıza ({len(mem.get('characters', {}))} karakter, "
                          f"{len(mem.get('terms', {}))} terim)")
                else:
                    print(f"{slug}: geçmişte memory.json bulunamadı.")
        # Kısa özetler catalog.json'a da girer (OPDS / okuyucular tek istekle görsün).
        write_catalog(work, args.repo)
        _run(["git", "add", "-A"], cwd=work)
        if not _run(["git", "status", "--porcelain"], cwd=work):
            print("Değişiklik yok.")
            return 0
        print(_run(["git", "status", "--short"], cwd=work))
        if args.dry_run:
            return 0
        name = _run(["git", "config", "user.name"], check=False) or "eptran-bot"
        mail = _run(["git", "config", "user.email"], check=False) or "eptran-bot@users.noreply.github.com"
        _run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "--quiet",
              "-m", "Ciltler arası bağlam: özet ve hafıza (" + ", ".join(slugs) + ")"], cwd=work)
        _run(["git", "push", "--quiet", "origin", "HEAD"], cwd=work)
        print("library main güncellendi.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
