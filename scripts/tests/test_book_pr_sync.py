"""scripts/book_pr_sync.py: gerçek (yerel) git depolarıyla."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import book_pr_sync as bps  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.remote, self.work = (os.path.join(self.tmp.name, n) for n in ("remote.git", "work"))
        git(self.tmp.name, "init", "-q", "--bare", "-b", "main", self.remote)
        git(self.tmp.name, "clone", "-q", self.remote, self.work)
        git(self.work, "config", "user.name", "t")
        git(self.work, "config", "user.email", "t@t")
        git(self.work, "checkout", "-q", "-B", "main")
        git(self.work, "commit", "-q", "--allow-empty", "-m", "ilk")
        self.commit("main", {bps.STATUS: {"book": "k-1"}, bps.WORDS: {"apple": True, "zil": False}, "kod.txt": "bir\n"})
        git(self.work, "checkout", "-q", "-b", "book/k-2")
        self.commit("book/k-2", {bps.STATUS: {"book": "k-2"}, bps.WORDS: {"apple": True, "cam": False, "zil": False},
                                 "output/k-2.txt": "metin\n"})

    def commit(self, branch, files):
        git(self.work, "checkout", "-q", branch)
        for path, content in files.items():
            full = os.path.join(self.work, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True))
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "x")
        git(self.work, "push", "-q", "origin", branch)

    def remote_file(self, branch, path):
        return git(self.remote, "show", f"{branch}:{path}")

    def test_bilinen_cakismalar_cozulur(self):
        self.commit("main", {bps.STATUS: {"book": "k-3"}, bps.WORDS: {"apple": False, "bal": False, "zil": False}, "kod.txt": "iki\n"})
        self.assertTrue(bps.sync("book/k-2", self.work))
        self.assertEqual(json.loads(self.remote_file("book/k-2", bps.STATUS)), {"book": "k-2"}, "kitabınki")
        words = self.remote_file("book/k-2", bps.WORDS)
        self.assertEqual(json.loads(words), {"apple": False, "bal": False, "cam": False, "zil": False}, "birleşim, main kazanır")
        self.assertEqual(words, json.dumps(json.loads(words), ensure_ascii=False, indent=2, sort_keys=True))
        self.assertEqual(self.remote_file("book/k-2", "kod.txt"), "iki")
        self.assertEqual(self.remote_file("book/k-2", "output/k-2.txt"), "metin")
        git(self.remote, "merge-base", "--is-ancestor", "main", "book/k-2")
        self.assertFalse(bps.sync("book/k-2", self.work), "ikinci kez iş yok")
        self.assertEqual(git(self.work, "worktree", "list").count("\n"), 0, "geçici çalışma ağacı kalmaz")

    def test_temiz_birlesen_dala_dokunulmaz(self):
        before = git(self.remote, "rev-parse", "book/k-2")
        self.commit("main", {"kod.txt": "iki\n"})
        self.assertFalse(bps.sync("book/k-2", self.work))
        self.assertEqual(git(self.remote, "rev-parse", "book/k-2"), before)

    def test_baska_cakisma_insana_kalir(self):
        self.commit("book/k-2", {"kod.txt": "dal\n"})
        self.commit("main", {"kod.txt": "main\n", bps.STATUS: {"book": "k-3"}})
        before = git(self.remote, "rev-parse", "book/k-2")
        with self.assertRaisesRegex(bps.SyncError, "kod.txt"):
            bps.sync("book/k-2", self.work)
        self.assertEqual(git(self.remote, "rev-parse", "book/k-2"), before)

    def test_dala_ayni_anda_yazilirsa_yeniden_dener(self):
        self.commit("main", {bps.STATUS: {"book": "k-3"}})
        real, other = bps._resolve, os.path.join(self.tmp.name, "other")
        git(self.tmp.name, "clone", "-q", "-b", "book/k-2", self.remote, other)
        git(other, "config", "user.name", "o")
        git(other, "config", "user.email", "o@o")
        calls = []

        def racing(tree, path):
            if not calls:     # çözüm sürerken başka bir iş dala yazar
                with open(os.path.join(other, "ek.txt"), "w") as f:
                    f.write("ek\n")
                git(other, "add", "-A")
                git(other, "commit", "-q", "-m", "ek")
                git(other, "push", "-q", "origin", "book/k-2")
            calls.append(path)
            real(tree, path)
        bps._resolve = racing
        self.addCleanup(setattr, bps, "_resolve", real)
        self.assertTrue(bps.sync("book/k-2", self.work))
        self.assertEqual(self.remote_file("book/k-2", "ek.txt"), "ek", "öteki işin yazdığı kaybolmaz")
        self.assertEqual(json.loads(self.remote_file("book/k-2", bps.STATUS)), {"book": "k-2"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
