#!/usr/bin/env python3
"""
eptran — scripts/book_pr_sync.py

Kitap PR'larında her seferinde çıkan iki çakışmayı kendisi çözer.

Her kitap dalı iki dosyayı değiştirir, main'de de arada merge edilen her kitapla ikisi değişir:
  * status.json                    — dalın kendi durumu: KİTABINKİ kalır.
  * dictionary/learned_words.json  — öğrenilen kelimeler: BİRLEŞİM; aynı kelimede main kazanır.
Bu yüzden iki kitap art arda bitince ikincinin PR'ı "çakışma var" diye bekliyor, elle çözülüyordu.

Ne zaman çalışır: ciltleme bitince PR açılmadan hemen önce (convert.yml) ve main her ilerlediğinde açık kitap
PR'ları için (book-pr-sync.yml). Temiz birleşen dala dokunulmaz (boşuna commit yok). Başka bir dosyada çakışma
varsa hiçbir şey yazılmaz, çıkış kodu 1 olur: o karar insanındır.

    python scripts/book_pr_sync.py --branch book/knh-5
    python scripts/book_pr_sync.py --open-prs
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

STATUS = "status.json"
WORDS = "dictionary/learned_words.json"
TRIES = 3


class SyncError(Exception):
    """Elle bakılması gereken durum."""


def _git(*args, cwd=None, check=True) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and proc.returncode:
        raise SyncError(f"git {args[0]} başarısız: {proc.stderr.strip()[-300:]}")
    return proc.stdout


def union_words(ours: str, theirs: str) -> str:
    """İki learned_words.json'un birleşimi; aynı kelimede main'in (theirs) değeri kalır. Biçim
    lib/dictionary._save_learned ile aynı."""
    merged = {**json.loads(ours), **json.loads(theirs)}
    return json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True)


def _resolve(tree: str, path: str) -> None:
    ours, theirs = (_git("show", f":{stage}:{path}", cwd=tree) for stage in (2, 3))
    text = ours if path == STATUS else union_words(ours, theirs)
    json.loads(text)
    with open(os.path.join(tree, path), "w", encoding="utf-8") as f:
        f.write(text)
    _git("add", "--", path, cwd=tree)


def sync(branch: str, repo_dir: str = ".") -> bool:
    """main'i dala birleştirir. Döner: dal güncellendi mi (False: zaten temiz birleşiyor)."""
    for attempt in range(1, TRIES + 1):
        _git("fetch", "--quiet", "origin", f"+refs/heads/main:refs/remotes/origin/main",
             f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=repo_dir)
        tmp = tempfile.mkdtemp(prefix="eptran-sync-")
        tree = os.path.join(tmp, "dal")
        try:
            _git("worktree", "add", "--quiet", "--detach", tree, f"origin/{branch}", cwd=repo_dir)
            _git("merge", "--no-commit", "--no-ff", "origin/main", cwd=tree, check=False)
            conflicts = _git("diff", "--name-only", "--diff-filter=U", cwd=tree).split()
            if not conflicts:
                return False
            other = sorted(set(conflicts) - {STATUS, WORDS})
            if other:
                raise SyncError(f"{branch}: elle çözülmesi gereken çakışma: {', '.join(other)}")
            for path in conflicts:
                _resolve(tree, path)
            _git("commit", "--quiet", "-m",
                 "main ile birleştirildi: " + ", ".join(
                     {STATUS: "status.json (kitabınki)", WORDS: "learned_words.json (birleşim)"}[p]
                     for p in sorted(conflicts)), cwd=tree)
            push = subprocess.run(["git", "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}"],
                                  cwd=tree, capture_output=True, text=True)
            if push.returncode == 0:
                print(f"{branch}: main birleştirildi, çakışma çözüldü ({', '.join(sorted(conflicts))}).")
                return True
            # Aynı anda dala başka bir iş yazdı: yenisini alıp baştan dene.
            print(f"{branch}: gönderilemedi ({attempt}/{TRIES}): {push.stderr.strip()[-200:]}")
        finally:
            _git("worktree", "remove", "--force", tree, cwd=repo_dir, check=False)
            shutil.rmtree(tmp, ignore_errors=True)
    raise SyncError(f"{branch}: {TRIES} denemede gönderilemedi.")


def open_book_branches() -> list:
    out = subprocess.run(["gh", "pr", "list", "--state", "open", "--base", "main", "--limit", "50",
                          "--json", "headRefName", "--jq", ".[].headRefName"],
                         capture_output=True, text=True, check=True).stdout
    return [b for b in out.split() if b.startswith("book/")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--branch", help="book/<slug>")
    which.add_argument("--open-prs", action="store_true", help="açık bütün kitap PR'ları")
    args = ap.parse_args(argv)
    branches = open_book_branches() if args.open_prs else [args.branch]
    if not branches:
        print("Açık kitap PR'ı yok.")
    failed = False
    for branch in branches:
        try:
            if not sync(branch):
                print(f"{branch}: çakışma yok, dokunulmadı.")
        except (SyncError, ValueError) as e:
            failed = True
            print(f"::error::{e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
